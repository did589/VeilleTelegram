# Dépendances tierces : inventaire provisoire

Les fichiers de l’archive Windows permettent d’identifier les familles suivantes. Les versions et licences exactes n’ont pas été intégralement vérifiées. Cette liste ne constitue pas un dossier complet de conformité pour la redistribution.

| Composant observé | Référence officielle |
| --- | --- |
| Python 3.14 (DLL et bibliothèque standard) | [Python licenses](https://docs.python.org/3/license.html) |
| PySide6 / Qt 6 / Shiboken6 | [Qt for Python licensing](https://doc.qt.io/qtforpython-6/licenses.html) |
| cryptg | [cryptg](https://pypi.org/project/cryptg/) |
| OpenSSL (libcrypto, libssl) | [OpenSSL license](https://www.openssl.org/source/license.html) |
| SQLite | [SQLite copyright](https://www.sqlite.org/copyright.html) |
| Bibliothèques runtime Microsoft | [Microsoft redistribution documentation](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files) |
| Autres composants natifs et modules embarqués | À identifier à partir de l’environnement de compilation et du code source |

Le marqueur du binaire est compatible avec un empaquetage PyInstaller ; son inventaire complet reste à établir.

Avant toute diffusion publique : retrouver les versions exactes, vérifier les droits et obligations de chaque composant, joindre les notices et textes de licence requis, et satisfaire les éventuelles obligations relatives au code source et au remplacement des bibliothèques. Qt/PySide6 peut relever de différentes licences selon la distribution utilisée.

## Dépendances déclarées dans les sources

- Telethon >= 1.36 : https://pypi.org/project/Telethon/
- cryptg >= 0.4 : https://pypi.org/project/cryptg/
- PySide6-Essentials >= 6.6 : https://pypi.org/project/PySide6-Essentials/
- PyInstaller : outil de construction référencé dans les scripts.

Les versions exactes ne sont pas verrouillées et leurs licences restent à vérifier.
