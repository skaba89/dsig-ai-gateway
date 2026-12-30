# Contrat des montants

Code : `finance/money.py`. **À valider par un responsable financier avant tout usage dans une application.**

| Sujet | Règle |
|---|---|
| Type | `Decimal`, `int` ou texte strict (`-1234.50`). `float`, booléen, espace, virgule, exposant, `NaN` : refusés |
| GNF, XOF | zéro décimale pour un montant final |
| EUR, USD | deux décimales |
| Limite | 18 chiffres avant la virgule par montant ; un total peut dépasser cette limite |
| PostgreSQL | `NUMERIC(18, 0)` pour le GNF, `NUMERIC(20, 2)` pour EUR et USD |
| JSON | texte décimal (`"1500000"`). Un nombre à virgule est refusé dès la lecture |
| Absent | erreur, jamais remplacé par zéro |
| Nul | accepté, sauf si l'appelant l'interdit ; refusé pour une écriture |
| Négatif | refusé, sauf demande explicite de l'appelant |
| Devises | jamais converties ni additionnées entre elles |

## Arrondi

Un calcul intermédiaire (taxe, prorata, intérêt) garde toutes ses décimales. Il devient un montant uniquement par
`arrondir(valeur, devise, regle)`, avec une règle **nommée** : `demi-superieur`, `demi-pair`, `inferieur` ou
`superieur`. Il n'y a pas de règle par défaut : le métier choisit.

`repartir(total, poids)` partage un montant sans perdre un franc : la somme des parts égale toujours le total.
