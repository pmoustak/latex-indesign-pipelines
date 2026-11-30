# texcanon: LaTeX → InDesign (Εκδόσεις Προπομπός)

Pipeline που μετατρέπει ελληνικά ακαδημαϊκά βιβλία από LaTeX σε canonical JSON και από εκεί σε InDesign, με απόδειξη πιστότητας του κειμένου. Πρώτο βιβλίο: Agresti & Kateri, «Θεμελίωση της Στατιστικής Επιστήμης για Επιστήμονες Δεδομένων».

**Χρήστης: Περικλής.** Γράφει και θέλει απαντήσεις **στα ελληνικά**. Αποφασίζει και εγκρίνει ο ίδιος.

## Κανόνας πιστότητας (απαράβατος, απόφαση Περικλή 30/11/2026)

1. **Αυθεντία είναι το κείμενο όπως είναι γραμμένο στο `.tex`.** Η μηχανή (pdfLaTeX) πρέπει να το τυπώνει αυτούσιο, και αυτό πάει στο InDesign.
2. **Οι επιμελητικές εκκρεμότητες μένουν αυτούσιες.** Τέτοιες είναι οι εναλλακτικές με «/» και τα placeholders. Αναφέρονται, δεν αλλάζουν, και δεν προτείνεται αντικατάσταση.
3. **Επιτρέπονται μόνο διορθώσεις εντολών,** ώστε η μηχανή να τυπώνει το γραμμένο κείμενο. Παράδειγμα: λείπει `\gr` → χάνονται όλα τα «ο». Οι λέξεις δεν αγγίζονται ποτέ.
4. **(α) Λατινικό γράμμα μέσα σε ελληνική λέξη, ή ελληνικό μέσα σε αγγλική:** θεωρείται λάθος πληκτρολόγησης. Η πρόταση είναι το σωστό γράμμα, ώστε η τυπωμένη λέξη να μείνει ίδια.
5. Κάθε διόρθωση γίνεται **μόνο στο `.tex`** και **μόνο με έγκριση του Περικλή**. Το pipeline και το Claude δεν διορθώνουν ποτέ μόνα τους. Το `book-src` είναι αντίγραφο μόνο για ανάγνωση. **Ανοιχτό:** δεν έχει οριστεί ακόμη ποιος εφαρμόζει τις εγκεκριμένες διορθώσεις και σε ποιο κύριο αρχείο του βιβλίου. Μετά από κάθε διορθωμένη έκδοση, το `book-src` ξαναφτιάχνεται από το νέο zip.

## Διαδρομές

| Τι | Πού |
|---|---|
| Repository | `C:\Users\User1\Desktop\Peri-M\La2X2In\latex-indesign-pipelines` (branch εργασίας `texcanon-builder`) |
| Python | `.venv\Scripts\python.exe` (3.13) και `.venv314\Scripts\python.exe` (3.14, στόχος, `.python-version`). Τα tests πρέπει να περνούν και στις δύο. Τα `python`/`py` στο PATH **δεν** λειτουργούν |
| Εξαρτήσεις | `pyproject.toml` (μόνο `jsonschema`, και για dev `pytest`, `pypdf`) + `uv.lock` με hashes. Περιβάλλον 3.14: `$env:UV_PROJECT_ENVIRONMENT=".venv314"; uv sync --frozen --extra dev`. Το `requirements-lock.txt` βγαίνει με `uv export` |
| Pandoc | `..\tools\pandoc-3.14\pandoc.exe`, κλειδωμένο με `tools/pandoc.lock.toml` (έκδοση και sha256) |
| TeX Live 2026 | `C:\texlive\2026\bin\windows\` (**όχι** στο PATH, πάντα με απόλυτη διαδρομή) |
| Πηγή βιβλίου (μόνο ανάγνωση) | `..\book-src\` (από το zip στο `..\`). Κύριο αρχείο `DS_book.tex`, κεφάλαια `Chapters\...` |
| PDF αναφοράς, λίστα QA | `..\ref-build\out-book\ref_book.pdf`, `..\ref-build\qa\book_qa.csv` |
| Αρχιτεκτονική | `docs/research/2026-11-30-architecture-blueprint.md` |

## Εντολές

```powershell
.venv\Scripts\python.exe -m pytest -q                                   # όλα τα tests
.venv\Scripts\python.exe -m texcanon build ..\c01.tex -o c01.json --report c01.report.json
.venv\Scripts\python.exe -m texcanon qa FILE... -o qa.json --csv qa.csv  # λίστα για τον επιμελητή
```

Για το PDF αναφοράς και την ανάγνωση των σφαλμάτων της μηχανής: skill `texcanon` (`.claude/skills/texcanon/SKILL.md`).

## Κώδικας (`texcanon/`)

- `latex.py`: αναλυτής. Παράγει τη ροή τυπωμένων χαρακτήρων με θέσεις στην πηγή, μαζί με ευρετήριο και παραπομπές.
- `preprocess.py`: σημάδια γραμμών `⟦L…⟧` πριν από το Pandoc.
- `pandoc.py`: εκτέλεση του Pandoc με sandbox, timeout και κλείδωμα.
- `builder.py`: Pandoc AST → canonical JSON.
- `fidelity.py`: σύγκριση ροής πηγής ↔ canonical.
- `qa.py`: ευρήματα QA (editorial/markup). Μόνο αναφέρει.
- `pipeline.py`: `convert` / `convert_file`.
- `policy.toml`: πώς αντιμετωπίζεται κάθε εντολή LaTeX και τα επίπεδα QA.
- `refbuild/`: scripts για το PDF αναφοράς (`make_wrapper.py`, `engine_report.py`).

## Τρόπος εργασίας

- TDD: πρώτα test που αποτυγχάνει, μετά κώδικας. Ένα commit ανά υποεργασία, στο `texcanon-builder`. Push μόνο όταν το ζητήσει ο Περικλής.
- Υλοποίηση καλά ορισμένων εργασιών από βοηθό Sonnet. Έλεγχος και αποφάσεις από την κύρια συνομιλία.
- Στο Bash, τα heredoc χαλάνε τα `\\`: τα scripts γράφονται με Write/Edit. Στο PowerShell 5.1 το git γράφει στο stderr και εμφανίζεται «NativeCommandError» ακόμη και όταν πετυχαίνει.
- Τα ελληνικά αρχεία ανοίγουν πάντα με `encoding="utf-8"`.

## Παράδοση στο τέλος κάθε συνεδρίας (υποχρεωτικό)

Πριν κλείσει η συνεδρία:

1. **`CHANGELOG.md`:** στο `[Unreleased]` μπαίνει τι άλλαξε, ποιες αποφάσεις πάρθηκαν, τι έγινε εκτός repository και τι εκκρεμεί.
2. **`CLAUDE.md`:** ενημερώνεται αν άλλαξαν εντολές, διαδρομές, κανόνες ή αποφάσεις.
3. **`.claude/skills/texcanon/SKILL.md`:** ενημερώνεται αν άλλαξε κάποια διαδικασία.

Το hook `.claude/hooks/handover_check.py` (Stop) δεν αφήνει να κλείσει η απάντηση όσο υπάρχουν commits που δεν έχουν καταγραφεί στο `CHANGELOG.md`. Ελέγχει μόνο το `CHANGELOG.md`. Για το `CLAUDE.md` και το skill απλώς το υπενθυμίζει.
