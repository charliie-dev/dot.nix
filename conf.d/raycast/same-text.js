// osascript -l JavaScript same-text.js <source.pdf> <copy.pdf>
// Fails when characters of the source are missing from the copy, whatever their order.
ObjC.import("Quartz");

function run([source, copy]) {
  const left = count(copy);
  for (const [char, n] of count(source)) {
    if ((left.get(char) || 0) < n) throw new Error(`the copy lost ${char}`);
  }
}

function count(path) {
  const pdf = $.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(path));
  const chars = new Map();
  // NFKC: a ligature may come out as separate letters.
  for (const char of (pdf.string.js || "").normalize("NFKC").replace(/\s/g, "")) {
    chars.set(char, (chars.get(char) || 0) + 1);
  }
  return chars;
}
