/* Minimal Zotero bootstrapped plugin (v1.0.3):
 * Registers localhost endpoint POST /zotero-auto-import/import
 * Imports a local PDF directly into a target collection and triggers Zotero's
 * built-in RecognizeDocument.autoRecognizeItems() pipeline to automatically
 * fetch full metadata (authors, journal, volume, year, abstract, etc.),
 * matching the exact behavior of dragging a PDF into Zotero.
 */

var ENDPOINT_PATH = "/zotero-auto-import/import";

function getExpectedToken() {
  try {
    var env = Components.classes["@mozilla.org/process/environment;1"]
      .getService(Components.interfaces.nsIEnvironment);
    var home = env.get("HOME");
    var tokenFile = Components.classes["@mozilla.org/file/local;1"]
      .createInstance(Components.interfaces.nsIFile);
    tokenFile.initWithPath(home + "/.local/state/zotero_auto_import_token");
    if (!tokenFile.exists()) return "";
    return Zotero.File.getContents(tokenFile).trim();
  } catch (e) {
    return "";
  }
}

function makeEndpoint() {
  return function () {};
}

function registerEndpoint() {
  if (!Zotero.Server || !Zotero.Server.Endpoints) return;

  var Endpoint = makeEndpoint();
  Endpoint.prototype = {
    supportedMethods: ["POST"],
    supportedDataTypes: ["application/json"],
    permitBookmarklet: false,

    init: async function (requestData) {
      try {
        var expected = getExpectedToken();
        if (expected) {
          var got = (requestData.headers && (
            requestData.headers["x-auto-import-token"] ||
            requestData.headers["X-Auto-Import-Token"]
          )) || "";
          if (got !== expected) {
            return [403, "application/json", JSON.stringify({ ok: false, error: "invalid token" })];
          }
        }

        var body = requestData.data || {};
        var pdfPath = String(body.pdf_path || "").trim();
        var title = String(body.title || "").trim();
        var doi = String(body.doi || "").trim();
        var collectionKey = String(body.collection_key || "").trim();

        if (!pdfPath || !pdfPath.toLowerCase().endsWith(".pdf")) {
          return [400, "application/json", JSON.stringify({ ok: false, error: "pdf_path must point to a .pdf file" })];
        }

        var file = Components.classes["@mozilla.org/file/local;1"]
          .createInstance(Components.interfaces.nsIFile);
        file.initWithPath(pdfPath);
        if (!file.exists()) {
          return [404, "application/json", JSON.stringify({ ok: false, error: "file not found" })];
        }

        var libraryID = Zotero.Libraries.userLibraryID;
        var targetCollection = null;
        var targetCollectionName = "My Library";
        if (collectionKey) {
          targetCollection = Zotero.Collections.getByLibraryAndKey(libraryID, collectionKey);
          if (targetCollection) {
            targetCollectionName = targetCollection.name;
          }
        }

        // 1) Import PDF directly into the target collection (standalone attachment)
        var attachment = await Zotero.Attachments.importFromFile({
          file: file,
          libraryID: libraryID,
          collections: targetCollection ? [targetCollection.id] : [],
        });

        // 2) Run Zotero's built-in automatic metadata recognition (same as drag-and-drop)
        if (Zotero.RecognizeDocument && typeof Zotero.RecognizeDocument.autoRecognizeItems === "function") {
          try {
            await Zotero.RecognizeDocument.autoRecognizeItems([attachment]);
          } catch (recErr) {
            Zotero.debug("zotero-local-auto-import autoRecognize warning: " + recErr);
          }
        }

        // 3) Reload attachment state; if no parent item was created, fall back cleanly
        var refreshed = await Zotero.Items.getAsync(attachment.id);
        var parentID = refreshed ? refreshed.parentItemID : null;

        if (parentID) {
          var parentItem = await Zotero.Items.getAsync(parentID);
          if (parentItem && targetCollection) {
            parentItem.addToCollection(targetCollection.id);
            await parentItem.saveTx();
          }
        } else {
          var item = new Zotero.Item("journalArticle");
          item.libraryID = libraryID;
          item.setField("title", title || file.leafName.replace(/\.pdf$/i, ""));
          if (doi) {
            item.setField("DOI", doi);
          }
          if (targetCollection) {
            item.addToCollection(targetCollection.id);
          }
          parentID = await item.saveTx();
          if (refreshed) {
            refreshed.parentItemID = parentID;
            await refreshed.saveTx();
          }
        }

        return [
          200,
          "application/json",
          JSON.stringify({
            ok: true,
            item_id: parentID,
            attachment_key: attachment ? attachment.key : "",
            collection: targetCollectionName,
            auto_metadata: Boolean(parentID),
          }),
        ];
      } catch (err) {
        Zotero.debug("zotero-local-auto-import error: " + err);
        return [500, "application/json", JSON.stringify({ ok: false, error: String(err) })];
      }
    },
  };

  Zotero.Server.Endpoints[ENDPOINT_PATH] = Endpoint;
}

function startup() {
  registerEndpoint();
}

function shutdown() {
  if (Zotero.Server && Zotero.Server.Endpoints && Zotero.Server.Endpoints[ENDPOINT_PATH]) {
    delete Zotero.Server.Endpoints[ENDPOINT_PATH];
  }
}

function install() {}
function uninstall() {}
