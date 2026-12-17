# VeilleTelegram

Application de bureau Python / Qt pour la consultation et l’archivage de messages Telegram dans un cadre autorisé.

**Version du code source : 0.1.0** · Français | [English](README.en.md)

## Présentation

Le projet comprend une interface graphique, une base SQLite locale, des fonctions de recherche et d’export CSV, ainsi qu’un manifeste et des empreintes SHA-256 pour vérifier l’intégrité des fichiers exportés. Les sources Python, scripts de construction Windows/Linux et tests sont inclus.

Le dépôt est préparé pour une revue privée. La disponibilité du code source ne constitue pas une autorisation de réutilisation ou de redistribution. L’outil ne doit jamais servir à surveiller des personnes sans autorisation, à constituer des dossiers personnels injustifiés ou à contourner les restrictions d’accès.

## Organisation

- `veille_tg/` : code Python et interface Qt.
- `tests/` : tests du noyau, du collecteur et de l’interface.
- `requirements.txt` : dépendances déclarées par le projet.
- `lancer_gui.py`, `veille_telegram.spec` : entrée et configuration de compilation.
- `construire_exe.bat`, `construire_linux.sh` : scripts de construction d’origine.
- `GUIDE_UTILISATEUR.txt` : guide d’origine, avec correction de la consigne relative aux avertissements Windows.
- `docs/` : limites, état de validation et préparation à la diffusion.

## Validation

Le test local du noyau (`python tests/test_core.py`) a réussi, sans connexion à Telegram. La syntaxe des fichiers Python a été vérifiée. Le collecteur et l’interface nécessitent des dépendances non disponibles dans l’environnement de validation ; leurs tests et la compilation restent à effectuer. Voir [le rapport](docs/VALIDATION.md).

## Données et sécurité

Les sessions Telegram et les paramètres sont conservés dans le profil local. La configuration JSON n’est pas chiffrée par l’application. Les bases, journaux, exports et médias peuvent contenir des informations personnelles, y compris des métadonnées. Une empreinte SHA-256 ne garantit ni la provenance d’un fichier ni sa valeur juridique.

Ne jamais envoyer de données collectées, fichiers de session ou identifiants dans ce dépôt, les tickets ou les demandes de modification. Respecter les autorisations, les conditions de Telegram et la réglementation applicable ; limiter la collecte et la durée de conservation. Voir [SECURITY.md](SECURITY.md) et [les limites](docs/PRESENTATION.md).

## Distribution et licence

L’exécutable Windows transmis séparément n’est pas inclus dans le dépôt. Sa correspondance exacte avec le code et son innocuité ne sont pas établies. La publication publique et toute distribution binaire restent soumises à la validation des droits, des dépendances et de la confidentialité. Voir [LICENSE_STATUS.md](LICENSE_STATUS.md) et [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Projet indépendant, non affilié à Telegram.
