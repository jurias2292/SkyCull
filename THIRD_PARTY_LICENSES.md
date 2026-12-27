# Third-Party Open-Source Licenses

**SkyCull**'s own source code is original and licensed under [LICENSE](LICENSE).  
Portable builds of SkyCull (`SkyCull.exe`, packaged in PyInstaller `onedir` mode with dynamically linked shared libraries) bundle and rely on the following third-party open-source projects, each remaining subject to its own license:

| Component | License | Project URL |
| :--- | :--- | :--- |
| **Python** | PSF License 2.0 | https://www.python.org/ |
| **PySide6 / Qt for Python** | GNU LGPL v3 | https://doc.qt.io/qtforpython-6/ |
| **SEP (`sep` / `sep-pjw`)** | GNU LGPL v3 / BSD-3-Clause / MIT (derived from SExtractor) | https://github.com/sep-developers/sep |
| **Astropy** | BSD-3-Clause | https://www.astropy.org/ |
| **NumPy** | BSD-3-Clause | https://numpy.org/ |
| **pyqtgraph** | MIT License | https://www.pyqtgraph.org/ |

---

## LGPL v3 Notice (PySide6 / Qt & SEP)

PySide6 (Qt for Python) and SEP are licensed under the **GNU Lesser General Public License v3.0 (LGPL-3.0)** (see https://www.gnu.org/licenses/lgpl-3.0.en.html).  
SkyCull is distributed as a portable `onedir` bundle in which PySide6/Qt and SEP shared libraries live dynamically inside `_internal/`, allowing users to inspect or replace those LGPL libraries in accordance with Section 4 of the LGPL v3. Source code for PySide6/Qt and SEP is publicly available from their respective upstream repositories linked above.

---

## Permissive Licenses Summary (BSD-3-Clause & MIT)

Astropy, NumPy, and pyqtgraph are redistributed in binary form under their respective BSD-3-Clause and MIT licenses, which permit redistribution in source and binary forms with copyright and license attribution, provided "AS IS" without warranty of any kind.
