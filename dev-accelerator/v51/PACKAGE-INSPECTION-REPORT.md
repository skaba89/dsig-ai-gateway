# Lecture des archives

`packages inspect` lit un wheel ou une archive source en mémoire et rend une décision.

| Décision | Motifs |
|---|---|
| REFUSE | quarantaine, empreinte différente, chemin invalide, lien, doublon, RECORD ou métadonnées incohérents, `.pth` exécutable, `sitecustomize`, `.pyc` sans source, dossier `.data` inattendu, effet dangereux à l'import ou à la construction, limite dépassée |
| A_REVOIR | archive source, code natif, point d'entrée, effet dans un sous-module non importé, fichier posé hors du paquet, dépendance hors du registre public |
| SANS_CONSTAT | rien relevé ; ce n'est pas une preuve d'innocuité |

Limites de lecture : archive 100 Mio, 200 Mio décompressés, 50 Mio par fichier, 10 000 fichiers, rapport de 200. Elles sont
vérifiées pendant la lecture, pas d'après les tailles annoncées. Le code natif n'est pas analysé.

**Résultats de la campagne.** Seules des archives fictives ont été lues, fabriquées par les tests et le laboratoire
([jeux d'essai](SYNTHETIC-SECURITY-FIXTURES.md)). Aucune archive des quatre paquets malveillants n'a été obtenue.
