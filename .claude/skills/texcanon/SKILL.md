---
name: texcanon
description: Use when working on the Propobos LaTeX→InDesign book pipeline (texcanon) - converting a chapter to canonical JSON, producing the QA / corrections list for the editor, compiling the reference PDF with pdfLaTeX, reading engine errors such as "Command \textomicron unavailable in encoding T1", missing «ο» in the PDF, Pandoc failing on a chapter, or proposing fixes to a .tex file of the book.
---

# texcanon: διαδικασίες

## Βασική αρχή

Αυθεντία είναι το **γραμμένο κείμενο** του `.tex`, και η μηχανή πρέπει να το τυπώνει αυτούσιο. Εσύ **αναφέρεις**, δεν διορθώνεις. Ο κανόνας είναι πλήρης στο `CLAUDE.md` του repository: διάβασέ τον πριν από κάθε πρόταση διόρθωσης.

Ο έλεγχος πιστότητας (`fidelity.py`) κάνει ολική στοίχιση: μία ακολουθία χαρακτήρων και δεικτών με τη σειρά ανάγνωσης, ίση με της πηγής, κενά αυστηρά. Μόνη ονομαστική εξαίρεση οι λεζάντες floats (και η αρχή μπλοκ για τα κενά, όπου όμως η πηγή πρέπει να έχει όριο ίδιου είδους: κενή γραμμή, `\item`, `&`, `\`, αλλιώς `BLOCK_SPLIT`/`BLOCK_MERGED`). Κόμβος `raw` ή άγνωστος τύπος στο έγγραφο, κενά διπλά ή στην άκρη μπλοκ, και πεδία ευρετηρίου που δεν βγαίνουν από το `raw` αποτυγχάνουν επίσης. Αποτυχία με `op: moved/order` σημαίνει ότι κάτι άλλαξε θέση, όχι περιεχόμενο.

## Γρήγορος οδηγός

| Θέλω | Κάνε |
|---|---|
| Λίστα QA για τον επιμελητή | §1 |
| PDF αναφοράς / σφάλματα μηχανής | §2 |
| Να ερμηνεύσω ένα εύρημα και να προτείνω διόρθωση | §3 |
| Άγνωστη εντολή (UNKNOWN_COMMAND) | §4 |
| Κλείσιμο συνεδρίας | §5 |
| Να διαβάσω αποτυχία πιστότητας (`report.fidelity`) | §6 |

Όλες οι εντολές τρέχουν από το repository `C:\Users\User1\Desktop\Peri-M\La2X2In\latex-indesign-pipelines`, με το `.venv\Scripts\python.exe`.

## §1 Λίστα QA

```powershell
$s = "..\book-src"
$f = @("$s\frontmatter\preface.tex") + (1..9 | % { "$s\Chapters\chapter$_\c0$_.tex" }) +
     @("$s\Chapters\Appendices\RApp.tex", "$s\Chapters\Appendices\PythonApp.tex", "$s\Chapters\Solutions\solutions_short.tex")
.venv\Scripts\python.exe -m texcanon qa @f -o ..\ref-build\qa\book_qa.json --csv ..\ref-build\qa\book_qa.csv
```

- Η πλήρης λίστα αρχείων του βιβλίου είναι οι γραμμές `\include{...}` του `DS_book.tex`, μαζί με τις σχολιασμένες `%\include{Chapters/...}`. Αν αλλάξει το βιβλίο, η λίστα παίρνεται από εκεί.
- Το CSV είναι UTF-8 με BOM, ώστε να ανοίγει σωστά στο Excel. Στήλες: `file, line, col, code, kind, level, text, proposal, msg`.
- Exit code 1 σημαίνει ότι υπάρχει εύρημα επιπέδου `error` ή ότι ένα αρχείο δεν μετατράπηκε. Αυτό είναι αναμενόμενο όσο η πηγή δεν είναι διορθωμένη.
- Τα επίπεδα ρυθμίζονται στο `texcanon/policy.toml`, πίνακας `[qa.levels]`.

## §2 PDF αναφοράς (pdfLaTeX, TeX Live 2026)

Η πηγή δεν αλλάζει ποτέ. Το `refbuild/make_wrapper.py` γράφει ξεχωριστό αρχείο build, που κρατά το preamble του `DS_book.tex` ίδιο byte προς byte.

```powershell
$root = "C:\Users\User1\Desktop\Peri-M\La2X2In"; $b = "C:\texlive\2026\bin\windows"
.venv\Scripts\python.exe -I refbuild\make_wrapper.py "$root\book-src" full "$root\ref-build\ref_book.tex"   # ή: chapter Chapters/chapter1/c01 <out.tex>
# στον φάκελο εξόδου: φτιάξε υποφακέλους Chapters\chapter1..9, Chapters\Appendices, Chapters\Solutions, frontmatter
$env:TEXINPUTS = "$root\book-src;"; $env:SOURCE_DATE_EPOCH = "1764460800"; $env:FORCE_SOURCE_DATE = "1"
& "$b\pdflatex.exe" -interaction=nonstopmode -file-line-error -recorder ref_book.tex   # 2 φορές
& "$b\makeindex.exe" s; & "$b\makeindex.exe" e; & "$b\pdflatex.exe" -interaction=nonstopmode -file-line-error -recorder ref_book.tex
.venv\Scripts\python.exe -I refbuild\engine_report.py <φάκελος εξόδου> ref_book
```

- Το `engine_report.py` δίνει σφάλματα ανά αρχείο και γραμμή, χαρακτήρες που χάθηκαν, παραπομπές που δεν βρέθηκαν, και τα `.ilg` του ευρετηρίου.
- Ο κωδικός εξόδου του pdfLaTeX είναι 1 όσο υπάρχουν σφάλματα, αλλά το PDF βγαίνει κανονικά.
- Επιβεβαίωσε στο PDF τι τυπώθηκε, με `pypdf` από το `.venv`. Μην το συμπεράνεις μόνο από το log.

## §3 Από εύρημα σε πρόταση

| Είδος (`kind`) | Τι σημαίνει | Τι προτείνεις |
|---|---|---|
| `editorial` (PLACEHOLDER, SLASH_ALTERNATIVE) | Το κείμενο δεν είναι τελικό | **Τίποτα.** Μένει αυτούσιο και απλώς αναφέρεται |
| `markup`, GREEK_IN_ENGLISH με γνήσιο ελληνικό κείμενο | Λείπει `\gr`, άρα η μηχανή χάνει τα «ο» | Προσθήκη `\gr` πριν από το ελληνικό κείμενο |
| `markup`, LATIN_IN_GREEK ή ελληνικό γράμμα σε αγγλική λέξη | Λάθος πληκτρολόγησης (απόφαση α) | Το σωστό γράμμα, όπως στο `proposal` |
| `markup`, SWITCH_EATS_SPACE | Το `\gr`/`\en` «τρώει» το κενό και κολλάνε λέξεις | `\gr{} ` ή `\en{} ` |
| `markup`, INDEX_RANGE / INDEX_EMPTY | Λάθος εύρη σελίδων στο ευρετήριο | Ζεύγος `\|(` και `\|)` στο ίδιο λήμμα |
| Σφάλμα μηχανής χωρίς κωδικό QA | Π.χ. `\$` αντί για `$`, ή αγκύλη που δεν κλείνει | Διόρθωση της εντολής. Δοκίμασέ τη σε **αντίγραφο** με pdfLaTeX πριν την προτείνεις |

**Δοκιμή διόρθωσης σε αντίγραφο:**

1. Αντίγραψε **μόνο** το κεφάλαιο στο `..\ref-build\trials\<όνομα>\Chapters\chapterN\cNN.tex`, με την ίδια σχετική διαδρομή, και κάνε την αλλαγή εκεί.
2. Τρέξε τη συνταγή της §2 σε λειτουργία `chapter`, με `$env:TEXINPUTS = "<trial>;$root\book-src;"`. Το αντίγραφο έχει προτεραιότητα, τα υπόλοιπα έρχονται από το `book-src`.
3. Έλεγξε το PDF με `pypdf`.

Κάθε πρόταση γράφεται ως **πριν → μετά της γραμμής του `.tex`, με αρχείο:γραμμή**. Αν η πρόταση αλλάζει έστω και ένα γράμμα λέξης (εκτός από την περίπτωση α), δεν είναι διόρθωση εντολής: σταμάτα και ρώτα τον Περικλή.

## §4 Άγνωστη εντολή

1. Βρες στο `book-src` τι κάνει η εντολή (`\newcommand` στο `DS_book.tex`, `FoundStatSci_book.sty`, `krantz.cls`).
2. Πρόσθεσέ τη στον σωστό πίνακα του `policy.toml` (`content`, `custom`, `layout`, `space`, `definition`).
3. Γράψε test, και τρέξε ξανά το QA και το build.

Μη βάλεις εντολή στο `layout` αν τυπώνει κείμενο: θα χαθεί κείμενο χωρίς να το πάρει κανείς είδηση.

## §5 Κλείσιμο συνεδρίας

Ενημέρωσε το `CHANGELOG.md` στην ενότητα `[Unreleased]`. Ενημέρωσε επίσης το `CLAUDE.md` και αυτό το skill, αν άλλαξαν εντολές, διαδρομές ή διαδικασίες. Το hook Stop ελέγχει ότι κάθε commit έχει καταγραφεί.

## §6 Αποτυχία πιστότητας

Το `report.fidelity` έχει `ok`, `obligations` (`content`, `order`, `whitespace`, …), `mismatches` (με `op`: `replace`/`delete`/`insert`/`moved`/`order`), `whitespace` και `sequences`. Οι κανόνες είναι πλήρεις στο docstring του `texcanon/fidelity.py`.

| Κωδικός | Τι σημαίνει |
|---|---|
| `op: moved` / `order` | Το περιεχόμενο είναι ίδιο, αλλά άλλαξε θέση |
| `WHITESPACE_LOST` / `WHITESPACE_ADDED` | Κενό που τυπώνει η μηχανή λείπει από το έγγραφο, ή προστέθηκε κενό που η μηχανή δεν τυπώνει |
| `WHITESPACE_FORM` | Διπλό κενό, tab ή αλλαγή γραμμής στο κείμενο, ή κενό στην άκρη μπλοκ ή τύπου |
| `BLOCK_SPLIT` / `BLOCK_MERGED` | Αρχή μπλοκ στο έγγραφο χωρίς όριο του ίδιου είδους στην πηγή, ή όριο της πηγής (`\item`, κελί, γραμμή, κενή γραμμή, υποσημείωση) που χάθηκε |
| `RAW_NODE`, `EMPTY_BLOCK`, `INVALID_DOC` | Ακατέργαστο LaTeX ή γραμμή που δεν υπάρχει στην πηγή, κενό μπλοκ, άγνωστος κόμβος ή κλειδί |
| `CODE_TEXT`, `VERB_TEXT`, `VERB_STAR` | Ο κώδικας ή το `\verb` διαφέρει από την πηγή, ή άλλαξε η σημαία του `\verb*` |
| `CAPTION_COUNT/TEXT/PLACE/SPLIT` | Λεζάντα που λείπει, διαφέρει, βρίσκεται σε άλλο float, ή άλλαξε το όριο short/long |
| `INDEX_FIELDS`, `URL_WHITESPACE` | Πεδία λήμματος που δεν βγαίνουν από το `raw`, ή κενό μέσα σε διεύθυνση |
| `MARKER_FLOAT` | Λήμμα, ετικέτα, παραπομπή ή εικόνα που στην πηγή είναι μέσα σε figure και στο έγγραφο έξω (ή αντίστροφα) |
| `UNKNOWN_COMMAND` | Εντολή ή περιβάλλον που ο αναλυτής δεν ξέρει τι τυπώνει. Δεν αποδεικνύεται τίποτα, γιατί ο έλεγχος αποτυγχάνει «κλειστά». Λύση: §4 |
| `CONTROL_CHAR` | Χαρακτήρας ελέγχου (π.χ. U+000C) στο έγγραφο. Το `^^L` είναι `\par` για τη μηχανή |

**Ετικέτα επικεφαλίδας (E1c).** Ένα `\label` αμέσως μετά από `\chapter`/`\section`/`\subsection`/`\subsubsection`, με μόνο κενά, σχόλια και μία αλλαγή γραμμής ανάμεσα, μπαίνει **μέσα** στην επικεφαλίδα του canonical. Με κενή γραμμή, κείμενο ή άλλη εντολή ανάμεσα, μένει όπου είναι γραμμένο.

**Κενά δίπλα σε δείκτες (κανόνας W2).** Η παραπομπή, η εικόνα και το σημάδι υποσημείωσης τυπώνουν κάτι, άρα το κενό πριν και μετά από αυτά ελέγχεται όπως για χαρακτήρα. Τα `\index` και `\label` δεν τυπώνουν τίποτα: το LaTeX κρατά **ένα** κενό γύρω τους, από όποια πλευρά κι αν είναι, και στην αρχή παραγράφου δεν τυπώνει το κενό που τα ακολουθεί. Γι' αυτό σε αυτά ελέγχεται μόνο σε ποιο μπλοκ βρίσκονται.

**Πριν πεις ότι φταίει η πηγή,** δες τα έγγραφα ευρημάτων στο `docs/research/` (γύρος 2: `2026-12-01-fidelity-attack-round2.md`, με στήλη κατάστασης). Οι ψευδείς αποτυχίες Β1–Β4 του γύρου 2 διορθώθηκαν στις 2/12. Δύο αποτυχίες είναι **σωστές**, παρότι μοιάζουν ψευδείς:

- **κενό `\verb||` ή `\emph{}` ανάμεσα σε δύο κενά:** το TeX τυπώνει πράγματι διπλό κενό, οπότε φταίει η πηγή,
- **`longtable` με `\endhead`:** η εντολή είναι άγνωστη (§4).

Από τις παρακάμψεις του γύρου 2, ανοιχτή μένει μόνο η Α9 (έμφαση), που πάει στον χωριστό έλεγχο μορφής (απόφαση Δ4). Ένα `ok: true` **δεν** εγγυάται την έμφαση, τη γλώσσα ή τη στοίχιση.

## Συνηθισμένα λάθη

- Χρήση του `python` από το PATH: δεν λειτουργεί. Χρησιμοποίησε το `.venv\Scripts\python.exe`.
- Το TeX καλείται χωρίς απόλυτη διαδρομή: δεν είναι στο PATH.
- «Διόρθωση» λέξεων, κάθετων ή placeholders: απαγορεύεται (§3).
- Συμπέρασμα «η μηχανή τυπώνει σωστά» μόνο από τον αναλυτή ή το Pandoc: δεν είναι αυθεντία. Έλεγξε το PDF.
- Αλλαγή αρχείου στο `book-src`: τα αρχεία είναι μόνο για ανάγνωση. Οι προτάσεις πάνε στον Περικλή.
