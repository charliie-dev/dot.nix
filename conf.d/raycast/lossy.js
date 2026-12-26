// osascript -l JavaScript lossy.js <file>
// Prints what compress.sh would silently lose from a PNG, TIFF, BMP or PDF, or nothing.
ObjC.import("ImageIO");
ObjC.import("Quartz");

function run([path]) {
  const url = $.NSURL.fileURLWithPath(path);
  if (/\.pdf$/i.test(path)) {
    const pdf = $.PDFDocument.alloc.initWithURL(url);
    for (let i = 0; i < pdf.pageCount; i++) {
      const notes = pdf.pageAtIndex(i).annotations;
      for (let j = 0; j < notes.count; j++) {
        if (notes.objectAtIndex(j).type.js === "Widget") return "form fields";
      }
    }
    return "";
  }
  const image = $.CGImageSourceCreateWithURL(url, $());
  if (/\.tiff?$/i.test(path) && $.CGImageSourceGetCount(image) > 1) return "pages";
  const properties = ObjC.castRefToObject($.CGImageSourceCopyPropertiesAtIndex(image, 0, $()));
  return ObjC.deepUnwrap(properties).Orientation > 1 ? "rotation" : "";
}
