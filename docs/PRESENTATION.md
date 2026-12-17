# Présentation et limites

Le code et le guide décrivent une interface Qt en quatre onglets (Connexion, Sources, Collecte, Données), un stockage SQLite local et des exports CSV avec manifeste et empreintes SHA-256. Le code de sélection des sources filtre les dialogues selon les catégories groupe/canal ; cela ne signifie pas que tous ces espaces sont publics. Toute utilisation nécessite une autorisation appropriée.

La configuration locale contient les identifiants API et n’est pas chiffrée par l’application. La base conserve notamment du JSON brut de messages ; les paramètres de confidentialité ne garantissent pas une anonymisation complète. Les fichiers de session donnent accès au compte et doivent rester privés. Le test du noyau ne remplace ni un audit de sécurité ni une vérification des droits de traitement ou de redistribution.
