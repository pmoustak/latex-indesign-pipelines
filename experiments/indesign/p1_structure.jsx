// Experiment P1 (texcanon M3): which structures survive  InDesign → ICML → place → IDML ?
// Footnote, AppliedLanguage (Greek / English: USA), index PageReference (current page and
// a range), XML element with an id attribute, HyperlinkTextDestination named "lbl:...".
// Usage (COM): app.doScript(File(thisFile), ScriptLanguage.JAVASCRIPT, [outDir])
// Creates its OWN documents and closes only them (never touches other open documents).
// Returns a text log; artifacts: <outDir>/p1_ref.icml, <outDir>/p1_roundtrip.idml
#target indesign

var outDir = (typeof arguments !== "undefined" && arguments.length) ? arguments[0] : Folder.temp.fsName;
var log = [];
function L(s) {                       // also appended to <outDir>/p1_log.txt after every step
    log.push(s);
    var f = File(outDir + "/p1_log.txt");
    f.encoding = "UTF-8"; f.open("a"); f.writeln(s); f.close();
}
function step(name, fn) {
    try { var r = fn(); L("OK   " + name + (r !== undefined ? " -> " + r : "")); return r; }
    catch (e) { L("FAIL " + name + " -> " + e + " (line " + e.line + ")"); return null; }
}

var GREEK = app.languagesWithVendors.itemByName("Greek");
var ENGLISH = app.languagesWithVendors.itemByName("English: USA");
var oldUI = app.scriptPreferences.userInteractionLevel;
app.scriptPreferences.userInteractionLevel = UserInteractionLevels.NEVER_INTERACT;

var docA = null, docB = null;
try {
    L("---- run " + new Date());
    docA = app.documents.add();          // with a window: placing into windowless documents hung InDesign 21.6
    docA.viewPreferences.horizontalMeasurementUnits = MeasurementUnits.POINTS;
    docA.viewPreferences.verticalMeasurementUnits = MeasurementUnits.POINTS;
    var tf = docA.pages[0].textFrames.add({geometricBounds: [36, 36, 700, 560]});
    var story = tf.parentStory;
    // paragraph 1: Greek with an English word; paragraph 2 and 3: plain Greek (for the range)
    tf.contents = "Η στατιστική επιστήμη με το λογισμικό R και την Python.\r" +
                  "Δεύτερη παράγραφος του εύρους.\r" +
                  "Τρίτη παράγραφος.";
    step("language Greek on whole story", function () { story.texts[0].appliedLanguage = GREEK; return story.texts[0].appliedLanguage.name; });
    var p0 = story.paragraphs[0].contents;
    var iR = p0.indexOf("R ");
    var iPy = p0.indexOf("Python");
    step("language English on 'R' and 'Python'", function () {
        story.characters.itemByRange(iR, iR).appliedLanguage = ENGLISH;
        story.characters.itemByRange(iPy, iPy + 5).appliedLanguage = ENGLISH;
        return story.characters[iPy].appliedLanguage.name;
    });
    var iDot = p0.indexOf(".");
    step("footnote after first sentence", function () {
        var fn = story.insertionPoints[iDot + 1].footnotes.add();
        fn.insertionPoints[-1].contents = " Σημείωση με ελληνικό κείμενο.";
        return story.footnotes.length;   // footnotes belong to the story, not the document
    });
    var idx = step("index", function () { return docA.indexes.length ? docA.indexes[0] : docA.indexes.add(); });
    step("index topic + PageReference current page", function () {
        var t = idx.topics.add("Στατιστική επιστήμη");
        t.pageReferences.add(story.insertionPoints[2], PageReferenceType.CURRENT_PAGE);
        return t.pageReferences.length;
    });
    step("index topic + PageReference for next 2 paragraphs (range)", function () {
        var t = idx.topics.add("Εύρος σελίδων");
        t.pageReferences.add(story.paragraphs[1].insertionPoints[0], PageReferenceType.FOR_NEXT_N_PARAGRAPHS, 2);
        return t.pageReferences.length;
    });
    step("hyperlink text destination lbl:ss-data", function () {
        docA.hyperlinkTextDestinations.add(story.paragraphs[1].insertionPoints[0], {name: "lbl:ss-data"});
        return docA.hyperlinkTextDestinations.length;
    });
    step("XML: tag story and paragraph 2 with id attribute", function () {
        var root = docA.xmlElements[0];
        var tStory = docA.xmlTags.add("chapter");
        var tPara = docA.xmlTags.add("para");
        var sEl = root.xmlElements.add(tStory);
        sEl.markup(story);
        var pEl = sEl.xmlElements.add(tPara, story.paragraphs[1].texts[0]);
        pEl.xmlAttributes.add("id", "p-0001");
        return docA.xmlElements[0].xmlElements.length + " root children";
    });
    step("export story as ICML", function () {
        story.exportFile(ExportFormat.INCOPY_MARKUP, File(outDir + "/p1_ref.icml"));
        return File(outDir + "/p1_ref.icml").exists;
    });

    // ---- round trip: place the ICML into a new document, export IDML
    docB = app.documents.add();
    var tfB = docB.pages[0].textFrames.add({geometricBounds: [36, 36, 700, 560]});
    step("place ICML into new document", function () { tfB.place(File(outDir + "/p1_ref.icml")); return tfB.parentStory.contents.length + " chars"; });
    step("unlink placed ICML", function () { var n = docB.links.length; for (var i = docB.links.length - 1; i >= 0; i--) docB.links[i].unlink(); return n + " link(s)"; });
    var sB = tfB.parentStory;
    step("B: text identical to A", function () { return sB.contents === story.contents; });
    step("B: footnotes", function () { return sB.footnotes.length + " [" + sB.footnotes[0].texts[0].contents + "]"; });
    step("B: languages", function () {
        var r = [], rs = sB.textStyleRanges;
        for (var i = 0; i < rs.length; i++) r.push(rs[i].appliedLanguage.name + ":" + rs[i].contents.length);
        return r.join(", ");
    });
    step("B: index topics / page references", function () {
        if (!docB.indexes.length) return "no index";
        var t = docB.indexes[0].allTopics, n = 0;
        for (var i = 0; i < t.length; i++) n += t[i].pageReferences.length;
        return t.length + " topics, " + n + " page refs";
    });
    step("B: hyperlink text destinations", function () {
        var r = []; for (var i = 0; i < docB.hyperlinkTextDestinations.length; i++) r.push(docB.hyperlinkTextDestinations[i].name);
        return docB.hyperlinkTextDestinations.length + " [" + r.join(",") + "]";
    });
    step("B: XML elements", function () {
        var all = docB.xmlElements[0].evaluateXPathExpression("//*"), r = [];
        for (var i = 0; i < all.length; i++) {
            var a = all[i].xmlAttributes.length ? all[i].xmlAttributes[0].name + "=" + all[i].xmlAttributes[0].value : "";
            r.push(all[i].markupTag.name + (a ? "(" + a + ")" : ""));
        }
        return r.join(" ");
    });
    step("export B as IDML", function () {
        docB.exportFile(ExportFormat.INDESIGN_MARKUP, File(outDir + "/p1_roundtrip.idml"));
        return File(outDir + "/p1_roundtrip.idml").exists;
    });
    step("export A as IDML (reference)", function () {
        docA.exportFile(ExportFormat.INDESIGN_MARKUP, File(outDir + "/p1_source.idml"));
        return File(outDir + "/p1_source.idml").exists;
    });
} catch (e) {
    L("FATAL " + e + " (line " + e.line + ")");
} finally {
    if (docB && docB.isValid) docB.close(SaveOptions.NO);
    if (docA && docA.isValid) docA.close(SaveOptions.NO);
    app.scriptPreferences.userInteractionLevel = oldUI;
}
log.join("\n");
