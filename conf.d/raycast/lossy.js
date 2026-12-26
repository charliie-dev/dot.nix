// osascript -l JavaScript lossy.js <file>
// Prints what compress.sh would silently lose from a PNG, TIFF, BMP, HEIC or PDF, or nothing.
ObjC.import("ImageIO");
ObjC.import("Quartz");
ObjC.bindFunction("CGPDFDocumentGetCatalog", ["void *", ["void *"]]);
ObjC.bindFunction("CGPDFDictionaryGetDictionary", ["bool", ["void *", "char *", "void **"]]);

function run([path]) {
  const url = $.NSURL.fileURLWithPath(path);
  return /\.pdf$/i.test(path) ? lostFromPDF(url) : lostFromImage(url, path);
}

function lostFromPDF(url) {
  const pdf = $.PDFDocument.alloc.initWithURL(url);
  // Ghostscript refuses locked and damaged files by itself.
  if (!(pdf.pageCount > 0)) return "";
  const names = Ref();
  const files = Ref();
  const catalog = $.CGPDFDocumentGetCatalog(pdf.documentRef);
  if (
    $.CGPDFDictionaryGetDictionary(catalog, "Names", names) &&
    $.CGPDFDictionaryGetDictionary(names[0], "EmbeddedFiles", files)
  ) {
    return "attachments";
  }
  for (let i = 0; i < pdf.pageCount; i++) {
    const notes = pdf.pageAtIndex(i).annotations;
    for (let j = 0; j < notes.count; j++) {
      if (notes.objectAtIndex(j).type.js === "Widget") return "form fields";
    }
  }
  return "";
}

function lostFromImage(url, path) {
  const image = $.CGImageSourceCreateWithURL(url, $());
  if (/\.(tiff?|heic)$/i.test(path) && $.CGImageSourceGetCount(image) > 1) return "images";
  const properties = ObjC.castRefToObject($.CGImageSourceCopyPropertiesAtIndex(image, 0, $()));
  // heic.js keeps the rotation of a HEIC.
  return !/\.heic$/i.test(path) && ObjC.deepUnwrap(properties).Orientation > 1 ? "rotation" : "";
}
