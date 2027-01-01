"""Facturation des abonnements : règles, limites et oracle indépendant. Données inventées."""

import calendar
import random
import unittest
from dataclasses import replace
from datetime import date, timedelta
from decimal import Context, Decimal, localcontext
from fractions import Fraction

from finance import billing
from finance.billing import A_JOUR, RELANCE_1, RELANCE_2, SUSPENDU, Refus
from finance.money import MontantInvalide
from finance.reconcile import AccesRefuse, Ecriture, rapprocher

TARIFS = {"essai": 0, "starter": 300_000, "autre": 300_000, "business": 900_000, "entreprise": 1_500_000}
NEUF = {"precedent": None}
AWA = "Awa Diallo"


def j(jour, mois=6, an=2026):
    return date(an, mois, jour)


def ecrit(ident, valeur, facture, jour, **autres):
    champs = {"tenant": "kora", "reference": facture.reference if facture else ""} | autres
    return Ecriture(ident, date=jour, montant=Decimal(valeur), **champs)


def souscrire(forfait="starter", jour=None):
    return billing.souscrire("kora", forfait, jour or j(1), TARIFS, **NEUF)


class Cycle(unittest.TestCase):
    def test_subscribe(self):
        abonnement, facture = souscrire()
        self.assertEqual((facture.montant, facture.echeance, facture.fin), (300_000, j(1), j(30)))
        self.assertEqual(facture.reference, "ABO/KORA/2026-06-01/STARTER")
        self.assertEqual(souscrire(jour=j(16))[1].montant, 150_000)
        self.assertEqual(souscrire(jour=j(30))[1].montant, 10_000)
        self.assertEqual(souscrire("essai")[1], None)
        self.assertEqual(abonnement.prix, 300_000)

    def test_upgrade_is_immediate(self):
        abonnement, _ = souscrire()
        abonnement, facture = billing.changer(abonnement, "business", j(16), TARIFS)
        vu = abonnement.forfait, facture.montant, facture.echeance
        self.assertEqual(vu, ("business", 300_000, j(16)))
        # Le mois suivant est au plein tarif du nouveau forfait.
        self.assertEqual(billing.renouveler(abonnement, j(1, 7), TARIFS)[1].montant, 900_000)
        # Deux hausses le même jour : deux factures distinctes.
        _, suite = billing.changer(abonnement, "entreprise", j(16), TARIFS)
        self.assertEqual(suite.montant, 300_000)
        self.assertNotEqual(suite.reference, facture.reference)

    def test_downgrade_waits(self):
        depart, _ = souscrire("business")
        attente, facture = billing.changer(depart, "starter", j(10), TARIFS)
        self.assertEqual((attente.forfait, attente.prochain, facture), ("business", "starter", None))
        suite, facture = billing.renouveler(attente, j(1, 7), TARIFS)
        self.assertEqual((suite.forfait, suite.prochain, facture.montant), ("starter", "", 300_000))
        # Redemander le forfait actuel, ou monter, annule la baisse.
        for forfait in ("business", "entreprise"):
            self.assertEqual(billing.changer(attente, forfait, j(11), TARIFS)[0].prochain, "")
        # Même prix : au mois suivant, sans facture.
        egal, facture = billing.changer(souscrire()[0], "autre", j(2), TARIFS)
        self.assertEqual((egal.forfait, egal.prochain, facture), ("starter", "autre", None))

    def test_price_change_during_month(self):
        """La différence se calcule sur le prix payé, pas sur le nouveau tarif de l'ancien forfait."""
        abonnement, _ = souscrire()
        nouveaux = TARIFS | {"starter": 600_000}
        self.assertEqual(billing.changer(abonnement, "business", j(1), nouveaux)[1].montant, 600_000)
        self.assertEqual(billing.renouveler(abonnement, j(1, 7), nouveaux)[1].montant, 600_000)

    def test_tiny_difference_makes_no_invoice(self):
        abonnement, _ = souscrire()
        nouveau, facture = billing.changer(abonnement, "plus", j(30), TARIFS | {"plus": 300_001})
        self.assertEqual((nouveau.forfait, facture), ("plus", None))

    def test_renewal_never_bills_twice_nor_skips(self):
        depart, _ = souscrire(jour=j(5, 12))
        self.assertEqual(billing.renouveler(depart, j(31, 12), TARIFS), (depart, None))
        suite, facture = billing.renouveler(depart, j(9, 1, 2027), TARIFS)
        self.assertEqual((facture.debut, facture.fin), (j(1, 1, 2027), j(31, 1, 2027)))
        self.assertEqual(facture.echeance, j(9, 1, 2027))  # émise en retard : due ce jour-là
        # Relancé depuis l'ancien état : même référence, donc jamais une seconde facture silencieuse.
        bis, double = billing.renouveler(depart, j(20, 1, 2027), TARIFS)
        self.assertEqual((bis, double.reference), (suite, facture.reference))
        self.assertEqual(billing.renouveler(suite, j(20, 1, 2027), TARIFS), (suite, None))
        with self.assertRaisesRegex(Refus, "précédent"):
            billing.renouveler(suite, j(1, 3, 2027), TARIFS)
        with self.assertRaisesRegex(Refus, "antérieure"):
            billing.renouveler(suite, j(31, 12), TARIFS)

    def test_cancel(self):
        depart, _ = souscrire("business")
        attente, _ = billing.changer(depart, "starter", j(3), TARIFS)
        fini = billing.resilier(attente, j(10))
        self.assertEqual((fini.fin, fini.prochain), (j(30), "starter"))
        self.assertEqual(billing.resilier(fini, j(4, 9)), fini)
        for jour in (j(1, 7), j(1, 9)):
            self.assertEqual(billing.renouveler(fini, jour, TARIFS), (fini, None))
        with self.assertRaisesRegex(Refus, "résilié"):
            billing.changer(fini, "entreprise", j(11), TARIFS)

    def test_return_after_cancel(self):
        depart, _ = souscrire()
        fini = billing.resilier(depart, j(10))
        self.assertEqual(billing.reprendre(fini, j(15)), replace(depart, jour=j(15)))
        # La baisse demandée avant la résiliation tient toujours après la reprise.
        baisse, _ = billing.changer(souscrire("business")[0], "starter", j(5), TARIFS)
        repris = billing.reprendre(billing.resilier(baisse, j(10)), j(11))
        self.assertEqual(billing.renouveler(repris, j(1, 7), TARIFS)[1].montant, 300_000)
        for ancien, jour in ((depart, j(15)), (depart, j(1, 9)), (fini, j(15)), (fini, j(30))):
            with self.assertRaisesRegex(Refus, "encore en service"):  # jours déjà payés
                billing.souscrire("kora", "starter", jour, TARIFS, precedent=ancien)
        _, facture = billing.souscrire("kora", "starter", j(1, 7), TARIFS, precedent=fini)
        self.assertEqual(facture.montant, 300_000)
        with self.assertRaises(AccesRefuse):
            billing.souscrire("autre", "starter", j(1, 7), TARIFS, precedent=fini)
        for abonnement, jour, motif in (
            (depart, j(15), "non résilié"),
            (fini, j(1, 7), "terminé"),
            (fini, j(9), "antérieure"),
        ):
            with self.assertRaisesRegex(Refus, motif):
                billing.reprendre(abonnement, jour)

    def test_refused(self):
        depart, _ = souscrire(jour=j(10))
        for jour, motif in ((j(9), "antérieure"), (j(10, 7), "mois"), (j(10, 6, 2027), "mois")):
            with self.assertRaisesRegex(Refus, motif):
                billing.changer(depart, "business", jour, TARIFS)
            with self.assertRaisesRegex(Refus, motif):
                billing.resilier(depart, jour)
        for tenant in ("", "Kora", "a/b", "a b", "kora\n", None):
            with self.assertRaises(Refus):
                billing.souscrire(tenant, "starter", j(1), TARIFS, **NEUF)
        for forfait in ("inconnu", None, "A/B"):
            with self.assertRaises(Refus):
                billing.souscrire("kora", forfait, j(1), TARIFS | {"A/B": 1}, **NEUF)
        with self.assertRaises(Refus):
            billing.souscrire("kora", "starter", "2026-06-01", TARIFS, **NEUF)
        for prix in (1.5, -1, None, "1.5"):
            with self.assertRaises(MontantInvalide):
                billing.souscrire("kora", "x", j(1), {"x": prix}, **NEUF)

    def test_independent_oracle(self):
        hasard = random.Random(49)  # noqa: S311 - données de test
        for _ in range(500):
            an, mois = hasard.choice((2024, 2026, 2027, 2100)), hasard.randint(1, 12)
            jours = calendar.monthrange(an, mois)[1]
            a, b = sorted(hasard.randint(1, jours) for _ in "ab")
            bas, haut = sorted(hasard.sample(range(1, 10**9), 2))
            tarifs = {"bas": bas, "haut": haut}
            abonnement, f1 = billing.souscrire("x", "bas", date(an, mois, a), tarifs, **NEUF)
            _, f2 = billing.changer(abonnement, "haut", date(an, mois, b), tarifs)
            for facture, prix, jour in ((f1, bas, a), (f2, haut - bas, b)):
                exact = Fraction(prix * (jours - jour + 1), jours)
                attendu = (2 * exact.numerator + exact.denominator) // (2 * exact.denominator)
                self.assertEqual(facture.montant if facture else 0, attendu)
            self.assertLessEqual(f1.montant if f1 else 0, bas)


class Paiements(unittest.TestCase):
    def setUp(self):
        _, self.facture = souscrire()

    def etat(self, ecritures, jour, factures=None):
        return billing.situation("kora", factures or [self.facture], ecritures, jour)

    def test_reminders_then_suspension(self):
        attendus = {0: A_JOUR, 2: A_JOUR, 3: RELANCE_1, 6: RELANCE_1, 7: RELANCE_2, 14: RELANCE_2}
        for jours, etat in (attendus | {15: SUSPENDU, 300: SUSPENDU}).items():
            vu = self.etat([], j(1) + timedelta(jours))
            self.assertEqual((vu["etat"], vu["retard_jours"]), (etat, jours))
            self.assertEqual(vu["impayees"], [self.facture.reference])
        self.assertEqual(self.etat([], date(2026, 5, 30))["impayees"], [])

    def test_payment_restores_access(self):
        paiement = ecrit("p1", 300_000, self.facture, j(20))
        self.assertEqual(self.etat([paiement], j(19))["etat"], SUSPENDU)
        vu = self.etat([paiement, paiement], j(20))  # un import répété ne paie pas deux fois
        self.assertEqual((vu["etat"], vu["impayees"], vu["trop_percus"]), (A_JOUR, [], []))
        for partiel in (
            ecrit("p1", 299_999, self.facture, j(2)),
            ecrit("p1", 300_000, self.facture, j(2), statut="en_attente"),
        ):
            self.assertEqual(self.etat([partiel], j(20))["etat"], SUSPENDU)

    def test_oldest_unpaid_invoice_decides(self):
        recente = replace(self.facture, reference="ABO/KORA/2026-06-17/X", echeance=j(17))
        vu = self.etat([], j(20), [self.facture, recente])
        self.assertEqual((vu["etat"], len(vu["impayees"])), (SUSPENDU, 2))
        payee = ecrit("p1", 300_000, self.facture, j(20))
        self.assertEqual(self.etat([payee], j(20), [self.facture, recente])["etat"], RELANCE_1)

    def test_unknown_reference_is_reported(self):
        vu = self.etat([ecrit("p1", 300_000, None, j(2))], j(4))
        self.assertEqual((vu["etat"], vu["non_affectees"]), (RELANCE_1, ["p1"]))

    def test_bounced_payment(self):
        paiement = ecrit("p1", 300_000, self.facture, j(2))
        retour = ecrit("r1", -300_000, None, j(5), nature="annulation", annule="p1")
        self.assertEqual(self.etat([paiement, retour], j(4))["etat"], A_JOUR)
        # Rejet tardif : le délai repart du rejet, avec ses relances.
        for jour, etat in ((5, A_JOUR), (8, RELANCE_1), (12, RELANCE_2), (20, SUSPENDU)):
            self.assertEqual(self.etat([paiement, retour], j(jour))["etat"], etat)
        # Payé et rejeté le même jour : la facture n'a jamais été soldée, le délai continue.
        meme_jour = [replace(paiement, date=j(16)), replace(retour, date=j(16))]
        self.assertEqual(self.etat(meme_jour, j(16))["etat"], SUSPENDU)
        # Facture payée avant son échéance puis rejetée : le délai part de l'échéance.
        tot = [replace(paiement, date=date(2026, 5, 20)), replace(retour, date=date(2026, 5, 25))]
        self.assertEqual(self.etat(tot, j(3))["etat"], A_JOUR)
        mauvais = (
            [retour],
            [paiement, replace(retour, montant=Decimal(-1))],
            [paiement, retour, replace(retour, id="r2")],
            [paiement, ecrit("p2", 300_000, self.facture, j(2)), retour, replace(retour, id="r2")],
            [replace(paiement, date=j(6)), retour],
            [replace(paiement, statut="en_attente"), retour],
            [paiement, retour, ecrit("r2", 300_000, None, j(6), nature="annulation", annule="r1")],
        )
        for ecritures in mauvais:
            with self.subTest(ecritures), self.assertRaises(Refus):
                self.etat(ecritures, j(9))

    def test_refused_entries(self):
        for valeur, nature in (
            (-1, "paiement"),
            (1, "avoir"),
            (1, "remboursement"),
            (1, "frais"),
            (1, "facture"),
        ):
            with self.assertRaises(Refus):
                self.etat([ecrit("x", valeur, self.facture, j(2), nature=nature)], j(3))
        for nature in ("avoir", "remboursement"):  # plus que dû, ou rendu sans avoir été reçu
            excessif = [ecrit("x", -300_001, self.facture, j(2), nature=nature)]
            self.assertEqual(self.etat(excessif, j(3))["anomalies"], [self.facture.reference])
            with self.assertRaises(Refus):
                billing.rembourser(self.facture, excessif, j(3), AWA)
        with self.assertRaises(MontantInvalide):
            self.etat([ecrit("x", 1, self.facture, j(2), devise="EUR")], j(3))
        with self.assertRaises(AccesRefuse):
            self.etat([ecrit("x", 1, self.facture, j(2), tenant="autre")], j(3))
        with self.assertRaises(AccesRefuse):
            billing.situation("autre", [self.facture], [], j(3))
        with self.assertRaisesRegex(Refus, "facture différente"):
            self.etat([], j(3), [self.facture, replace(self.facture, montant=Decimal(1))])
        self.assertEqual(len(self.etat([], j(3), [self.facture] * 2)["impayees"]), 1)

    def test_late_invoice_does_not_suspend_at_once(self):
        _, tardive = billing.renouveler(souscrire()[0], j(20, 7), TARIFS)
        self.assertEqual(self.etat([], j(20, 7), [tardive])["etat"], A_JOUR)
        self.assertEqual(self.etat([], j(23, 7), [tardive])["etat"], RELANCE_1)
        # Rattrapage de juillet en août : due le jour réel d'émission.
        suite, tardive = billing.renouveler(souscrire()[0], j(1, 7), TARIFS, emise=j(16, 8))
        self.assertEqual((tardive.debut, tardive.fin, tardive.echeance), (j(1, 7), j(31, 7), j(16, 8)))
        self.assertEqual(billing.renouveler(suite, j(16, 8), TARIFS)[1].debut, j(1, 8))
        with self.assertRaisesRegex(Refus, "émission"):
            billing.renouveler(suite, j(1, 8), TARIFS, emise=j(31, 7))

    def test_iterators(self):
        vu = billing.situation("kora", iter([self.facture]), iter([]), j(20))
        self.assertEqual(vu["etat"], SUSPENDU)

    def test_caller_decimal_precision(self):
        paiement = ecrit("p1", 423_457, self.facture, j(2))
        retour = ecrit("r1", -423_457, None, j(2), nature="annulation", annule="p1")
        with localcontext(Context(prec=2)):
            self.assertEqual(self.etat([paiement], j(3))["trop_percus"], [self.facture.reference])
            self.assertEqual(self.etat([paiement, retour], j(3))["impayees"], [self.facture.reference])
            rendu = billing.rembourser(self.facture, [paiement], j(3), AWA)["ecriture"]
        self.assertEqual(rendu.montant, -123_457)

    def test_reconciles_with_bank_statement(self):
        ecriture = ecrit("F1", 300_000, self.facture, j(1), nature="facture")
        rapport = rapprocher("kora", [ecrit("B1", 300_000, self.facture, j(2))], [ecriture])
        self.assertEqual([x["decision"] for x in rapport["groupes"]], ["RAPPROCHE"])


class Suspension(unittest.TestCase):
    def setUp(self):
        self.abonnement, self.facture = souscrire("business")
        self.suspendu = billing.suspendre(self.abonnement, [self.facture], [], j(16))
        self.regle = [ecrit("p1", 900_000, self.facture, j(16))]

    def revenir(self, jour, ecritures=None, abonnement=None):
        ecritures = self.regle if ecritures is None else ecritures
        return billing.reactiver(abonnement or self.suspendu, [self.facture], ecritures, jour, TARIFS)

    def test_no_invoice_while_suspended(self):
        self.assertEqual(self.suspendu.suspendu, j(16))
        for jour in (j(1, 7), j(1, 9)):
            self.assertEqual(billing.renouveler(self.suspendu, jour, TARIFS), (self.suspendu, None))
        self.assertEqual(billing.suspendre(self.suspendu, [self.facture], [], j(1, 9)), self.suspendu)
        with self.assertRaisesRegex(Refus, "suspendu"):
            billing.changer(self.suspendu, "entreprise", j(17), TARIFS)

    def test_return_pays_remaining_days_only(self):
        retour, facture = self.revenir(j(20))  # même mois, déjà facturé
        self.assertEqual((retour.suspendu, facture), (None, None))
        retour, facture = self.revenir(j(16, 9))
        self.assertEqual((facture.montant, facture.echeance, retour.suspendu), (450_000, j(16, 9), None))
        self.assertEqual(billing.renouveler(retour, j(1, 10), TARIFS)[1].montant, 900_000)
        # Une baisse demandée avant la suspension s'applique au retour.
        attente = replace(self.suspendu, prochain="starter")
        self.assertEqual(self.revenir(j(1, 7), abonnement=attente)[1].montant, 300_000)

    def test_debt_first(self):
        for ecritures in ([], [ecrit("p1", 899_999, self.facture, j(16))]):
            with self.assertRaisesRegex(Refus, "dette"):
                self.revenir(j(1, 9), ecritures)
        with self.assertRaisesRegex(Refus, "factures"):
            billing.reactiver(self.suspendu, iter([]), [], j(20), TARIFS)
        with self.assertRaisesRegex(Refus, "non suspendu"):
            self.revenir(j(20), abonnement=self.abonnement)
        with self.assertRaisesRegex(Refus, "antérieure"):
            self.revenir(j(15))

    def test_suspension_needs_enough_delay(self):
        for jour, ecritures in ((j(15), []), (j(16), self.regle)):
            with self.assertRaisesRegex(Refus, "insuffisant"):
                billing.suspendre(self.abonnement, [self.facture], ecritures, jour)
        for jour in (j(1, 8), date(2026, 5, 31)):
            with self.assertRaisesRegex(Refus, "mois"):
                billing.suspendre(self.abonnement, [self.facture], [], jour)

    def test_threshold_reached_on_first_of_month(self):
        """Le mois qui commence suspendu n'est jamais facturé."""
        abonnement, facture = souscrire("business", j(17, 7))
        with self.assertRaisesRegex(Refus, "insuffisant"):
            billing.suspendre(abonnement, [facture], [], j(31, 7))
        suspendu = billing.suspendre(abonnement, [facture], [], j(1, 8))
        self.assertEqual((suspendu.suspendu, suspendu.jour), (j(1, 8), j(31, 7)))
        self.assertEqual(billing.renouveler(suspendu, j(1, 8), TARIFS), (suspendu, None))
        regle = [ecrit("p1", facture.montant, facture, j(1, 8))]
        for jour, du in ((j(1, 8), 900_000), (j(20, 9), 330_000)):
            self.assertEqual(billing.reactiver(suspendu, [facture], regle, jour, TARIFS)[1].montant, du)
        for operation in (
            lambda: billing.reactiver(suspendu, [facture], regle, j(31, 7), TARIFS),
            lambda: billing.resilier(suspendu, j(31, 7)),
        ):
            with self.assertRaisesRegex(Refus, "antérieure"):
                operation()
        self.assertEqual(billing.resilier(suspendu, j(5, 8)).fin, j(31, 7))

    def test_cancel_while_suspended(self):
        fini = billing.resilier(self.suspendu, j(10, 8))
        self.assertEqual(fini.fin, j(30))
        with self.assertRaisesRegex(Refus, "terminé"):
            self.revenir(j(11, 8), abonnement=fini)
        with self.assertRaisesRegex(Refus, "antérieure"):
            billing.resilier(self.suspendu, j(15))
        # Retour par une nouvelle souscription, au prorata.
        _, facture = billing.souscrire("kora", "business", j(17, 8), TARIFS, precedent=fini)
        self.assertEqual(facture.montant, 435_484)
        # Résilié puis réactivé dans le mois payé : le service finit comme prévu.
        self.assertEqual(self.revenir(j(20), abonnement=billing.resilier(self.suspendu, j(17)))[0].fin, j(30))


class Remboursements(unittest.TestCase):
    def setUp(self):
        _, self.facture = souscrire()
        self.paiement = ecrit("p1", 300_000, self.facture, j(1))

    def test_double_payment(self):
        ecritures = [self.paiement, ecrit("p2", 300_000, self.facture, j(2))]
        vu = billing.situation("kora", [self.facture], ecritures, j(3))
        self.assertEqual(vu["trop_percus"], [self.facture.reference])
        rendu = billing.rembourser(self.facture, ecritures, j(3), f" {AWA} ")
        self.assertEqual((rendu["ecriture"].montant, rendu["valide_par"]), (-300_000, AWA))
        # Proposer deux fois donne la même écriture ; une fois enregistrée, il ne reste rien à rendre.
        self.assertEqual(billing.rembourser(self.facture, ecritures, j(3), AWA), rendu)
        ecritures.append(rendu["ecriture"])
        with self.assertRaisesRegex(Refus, "aucun trop-perçu"):
            billing.rembourser(self.facture, ecritures, j(3), AWA)
        self.assertEqual(billing.situation("kora", [self.facture], ecritures, j(30))["etat"], A_JOUR)
        # Un troisième paiement est rendu sous un autre identifiant.
        ecritures.append(ecrit("p3", 300_000, self.facture, j(4)))
        suite = billing.rembourser(self.facture, ecritures, j(4), AWA)["ecriture"]
        self.assertNotEqual(suite.id, rendu["ecriture"].id)

    def test_pending_refund_is_not_paid_twice(self):
        ecritures = [self.paiement, ecrit("p2", 300_000, self.facture, j(2))]
        rendu = billing.rembourser(self.facture, ecritures, j(3), AWA)["ecriture"]
        for attente in (replace(rendu, statut="en_attente"), replace(rendu, date=j(9))):
            with self.assertRaisesRegex(Refus, "en attente"):
                billing.rembourser(self.facture, [*ecritures, attente], j(4), AWA)

        rejet = ecrit("r2", -300_000, None, j(3), nature="annulation", annule="p2", statut="en_attente")
        with self.assertRaisesRegex(Refus, "en attente"):  # le second paiement est en train d'être rejeté
            billing.rembourser(self.facture, [*ecritures, rejet], j(4), AWA)
        futur = replace(rendu, statut="en_attente")
        with self.assertRaisesRegex(Refus, "en attente"):
            billing.rembourser(self.facture, iter([*ecritures, futur]), j(4), AWA)

    def test_bounced_refund_is_due_again(self):
        ecritures = [self.paiement, ecrit("p2", 300_000, self.facture, j(2))]
        rendu = billing.rembourser(self.facture, ecritures, j(3), AWA)["ecriture"]
        ecritures += [rendu, ecrit("r1", 300_000, None, j(4), nature="annulation", annule=rendu.id)]
        suite = billing.rembourser(self.facture, ecritures, j(5), AWA)["ecriture"]
        self.assertEqual((suite.montant, suite.id != rendu.id), (-300_000, True))

    def test_cancelled_credit_note(self):
        avoir = billing.corriger(self.facture, [], 200_000, j(3), AWA)["ecriture"]
        erreur = ecrit("r1", 100_000, None, j(4), nature="annulation", annule=avoir.id)
        ecritures = [ecrit("p1", 200_000, self.facture, j(1)), avoir]
        self.assertEqual(self.etat_final(ecritures)[0], A_JOUR)
        self.assertEqual(self.etat_final([*ecritures, erreur])[0], SUSPENDU)

    def test_payment_bounced_after_refund(self):
        avoir = billing.corriger(self.facture, [self.paiement], 200_000, j(2), AWA)["ecriture"]
        ecritures = [self.paiement, avoir]
        ecritures.append(billing.rembourser(self.facture, ecritures, j(3), AWA)["ecriture"])
        ecritures.append(ecrit("r1", -300_000, None, j(6), nature="annulation", annule="p1"))
        vu = billing.situation("kora", [self.facture], ecritures, j(21))
        self.assertEqual((vu["etat"], vu["anomalies"]), (SUSPENDU, [self.facture.reference]))

    def test_billing_error(self):
        avoir = billing.corriger(self.facture, [self.paiement], 200_000, j(3), AWA)["ecriture"]
        self.assertEqual((avoir.montant, avoir.nature), (-100_000, "avoir"))
        ecritures = [self.paiement, avoir]
        rendu = billing.rembourser(self.facture, ecritures, j(3), AWA)["ecriture"]
        self.assertEqual(rendu.montant, -100_000)
        # La facture corrigée puis remboursée reste soldée.
        self.assertEqual(self.etat_final([*ecritures, rendu]), (A_JOUR, [], []))
        for juste in (200_000, 300_000):
            with self.assertRaisesRegex(Refus, "diminuer"):
                billing.corriger(self.facture, ecritures, juste, j(3), AWA)

    def etat_final(self, ecritures):
        vu = billing.situation("kora", [self.facture], ecritures, j(30))
        return vu["etat"], vu["impayees"], vu["trop_percus"]

    def test_unpaid_error_gives_no_money(self):
        avoir = billing.corriger(self.facture, [], 0, j(3), AWA)["ecriture"]
        self.assertEqual(self.etat_final([avoir]), (A_JOUR, [], []))
        with self.assertRaisesRegex(Refus, "aucun trop-perçu"):
            billing.rembourser(self.facture, [avoir], j(3), AWA)

    def test_cancellation_refunds_nothing(self):
        billing.resilier(souscrire()[0], j(2))
        with self.assertRaisesRegex(Refus, "aucun trop-perçu"):
            billing.rembourser(self.facture, [self.paiement], j(2), AWA)

    def test_only_a_person_approves(self):
        double = [self.paiement, ecrit("p2", 300_000, self.facture, j(2))]
        for nom in ("", None, [AWA], "claude", "DSIG", "ok"):
            with self.assertRaisesRegex(Refus, "personne"):
                billing.rembourser(self.facture, double, j(3), nom)
            with self.assertRaisesRegex(Refus, "personne"):
                billing.corriger(self.facture, double, 1, j(3), nom)


if __name__ == "__main__":
    unittest.main()
