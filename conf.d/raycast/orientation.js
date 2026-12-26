// osascript -l JavaScript orientation.js <image>
// Prints the EXIF orientation, 1 (upright) to 8. sips does not report it.
ObjC.import("ImageIO");

function run([path]) {
  const image = $.CGImageSourceCreateWithURL($.NSURL.fileURLWithPath(path), $());
  const properties = ObjC.castRefToObject($.CGImageSourceCopyPropertiesAtIndex(image, 0, $()));
  return ObjC.deepUnwrap(properties).Orientation || 1;
}
