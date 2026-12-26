// osascript -l JavaScript heic.js <from> <to>
// Encodes a HEIC again at a lower quality. sips would drop the gain map that makes a photo HDR.
// Depth data and the place where the photo was taken are left out.
ObjC.import("ImageIO");

function run([from, to]) {
  const file = (path) => $.NSURL.fileURLWithPath(path);
  const source = $.CGImageSourceCreateWithURL(file(from), $());
  const target = $.CGImageDestinationCreateWithURL(file(to), $("public.heic"), 1, $());
  const options = {
    kCGImageDestinationLossyCompressionQuality: 0.6,
    kCGImageDestinationPreserveGainMap: true,
    kCGImageMetadataShouldExcludeGPS: true,
    // Photo editors write the name of the place here.
    "{IPTC}": $.NSNull.null,
  };
  $.CGImageDestinationAddImageFromSource(target, source, 0, $(options));
  if (!$.CGImageDestinationFinalize(target)) throw new Error("could not write the HEIC");
}
