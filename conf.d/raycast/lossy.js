// osascript -l JavaScript lossy.js <file>
// Prints what the lossy tools in compress.sh would drop from a PNG, TIFF, BMP, HEIC or PDF, or
// nothing.
ObjC.import("ImageIO");
ObjC.import("Quartz");
ObjC.bindFunction("CGPDFDocumentGetCatalog", ["void *", ["void *"]]);
ObjC.bindFunction("CGPDFDictionaryGetDictionary", ["bool", ["void *", "char *", "void **"]]);
ObjC.bindFunction("CGPDFDictionaryGetInteger", ["bool", ["void *", "char *", "long *"]]);

function run([path]) {
  const url = $.NSURL.fileURLWithPath(path);
  return /\.pdf$/i.test(path) ? lostFromPDF(url) : lostFromImage(url, path);
}

function lostFromPDF(url) {
  const pdf = $.PDFDocument.alloc.initWithURL(url);
  // Ghostscript and qpdf refuse locked and damaged files by themselves.
  if (!(pdf.pageCount > 0)) return "";
  const catalog = $.CGPDFDocumentGetCatalog(pdf.documentRef);
  // A signature need not show on a page. Bit 1 of SigFlags says that there is one.
  const fields = Ref();
  const flags = Ref();
  if (
    $.CGPDFDictionaryGetDictionary(catalog, "AcroForm", fields) &&
    $.CGPDFDictionaryGetInteger(fields[0], "SigFlags", flags) &&
    flags[0] & 1
  ) {
    return "signature";
  }
  let form = false;
  for (let i = 0; i < pdf.pageCount; i++) {
    const notes = pdf.pageAtIndex(i).annotations;
    for (let j = 0; j < notes.count; j++) {
      const note = notes.objectAtIndex(j);
      if (note.type.js !== "Widget") continue;
      // PDFKit does not tell whether the field has been signed yet.
      if (note.widgetFieldType.js === "/Sig") return "signature";
      form = true;
    }
  }
  if (form) return "form fields";
  const names = Ref();
  const files = Ref();
  if (
    $.CGPDFDictionaryGetDictionary(catalog, "Names", names) &&
    $.CGPDFDictionaryGetDictionary(names[0], "EmbeddedFiles", files)
  ) {
    return "attachments";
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
