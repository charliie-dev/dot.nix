// osascript -l JavaScript lossy.js <file>
// Prints what the lossy tools in compress.sh would drop from a PNG, TIFF, BMP, HEIC or PDF, or
// nothing.
ObjC.import("ImageIO");
ObjC.import("Quartz");
ObjC.bindFunction("CGPDFDocumentGetCatalog", ["void *", ["void *"]]);
ObjC.bindFunction("CGPDFDictionaryGetDictionary", ["bool", ["void *", "char *", "void **"]]);
ObjC.bindFunction("CGPDFDictionaryGetArray", ["bool", ["void *", "char *", "void **"]]);
ObjC.bindFunction("CGPDFDictionaryGetObject", ["bool", ["void *", "char *", "void **"]]);
ObjC.bindFunction("CGPDFDictionaryGetName", ["bool", ["void *", "char *", "char **"]]);
ObjC.bindFunction("CGPDFArrayGetCount", ["unsigned long", ["void *"]]);
ObjC.bindFunction("CGPDFArrayGetDictionary", ["bool", ["void *", "unsigned long", "void **"]]);

function run([path]) {
  const url = $.NSURL.fileURLWithPath(path);
  return /\.pdf$/i.test(path) ? lostFromPDF(url) : lostFromImage(url, path);
}

function lostFromPDF(url) {
  const pdf = $.PDFDocument.alloc.initWithURL(url);
  // Ghostscript and qpdf refuse locked and damaged files by themselves.
  if (!(pdf.pageCount > 0)) return "";
  const catalog = $.CGPDFDocumentGetCatalog(pdf.documentRef);
  // Fields need not show on a page, so the list of the form counts as well as the pages.
  const acroForm = Ref();
  let form = false;
  if ($.CGPDFDictionaryGetDictionary(catalog, "AcroForm", acroForm)) {
    const types = fieldTypes(acroForm[0], "Fields");
    if (types.includes("Sig")) return "signature";
    // An XFA form may list no fields.
    form = types.length > 0 || $.CGPDFDictionaryGetObject(acroForm[0], "XFA", Ref());
  }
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

// The type of every field below a node, or "" where it has none.
function fieldTypes(node, key, types = []) {
  const list = Ref();
  if (!$.CGPDFDictionaryGetArray(node, key, list)) return types;
  for (let i = 0; i < $.CGPDFArrayGetCount(list[0]); i++) {
    const field = Ref();
    if (!$.CGPDFArrayGetDictionary(list[0], i, field)) continue;
    const type = Ref();
    types.push($.CGPDFDictionaryGetName(field[0], "FT", type) ? type[0] : "");
    // In a damaged file a field can hold itself.
    if (types.length > 20000) throw new Error("the form has no end");
    fieldTypes(field[0], "Kids", types);
  }
  return types;
}

function lostFromImage(url, path) {
  const image = $.CGImageSourceCreateWithURL(url, $());
  if (/\.(tiff?|heic)$/i.test(path) && $.CGImageSourceGetCount(image) > 1) return "images";
  const properties = ObjC.castRefToObject($.CGImageSourceCopyPropertiesAtIndex(image, 0, $()));
  // heic.js keeps the rotation of a HEIC.
  return !/\.heic$/i.test(path) && ObjC.deepUnwrap(properties).Orientation > 1 ? "rotation" : "";
}
