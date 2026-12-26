// osascript -l JavaScript to-clipboard.js <image|files> <path>...
// image: the picture itself, so it pastes inline. files: file references, like ⌘C in Finder.
ObjC.import("AppKit");

function run([mode, ...paths]) {
  const items = $.NSMutableArray.alloc.init;
  for (const path of paths) {
    const item = $.NSPasteboardItem.alloc.init;
    if (mode === "image") {
      const type = $.NSWorkspace.sharedWorkspace.typeOfFileError(path, null);
      item.setDataForType($.NSData.dataWithContentsOfFile(path), type);
    } else {
      item.setStringForType($.NSURL.fileURLWithPath(path).absoluteString, "public.file-url");
    }
    // Clop's marker: if Clop is running, its clipboard watcher leaves these items alone.
    item.setStringForType("true", "clop.optimisation.status");
    items.addObject(item);
  }
  const pb = $.NSPasteboard.generalPasteboard;
  pb.clearContents;
  if (!pb.writeObjects(items)) throw new Error("could not write to the clipboard");
}
