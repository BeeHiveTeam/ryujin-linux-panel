const {readFileSync} = require("node:fs");
const path = require("node:path");

const assets = new Map([
  ["/", ["index.html", "text/html; charset=utf-8"]],
  ["/panel.css", ["panel.css", "text/css; charset=utf-8"]],
  ["/i18n.js", ["i18n.js", "text/javascript; charset=utf-8"]],
]);

function uiAsset(pathname) {
  const asset = assets.get(pathname);
  if (!asset) return null;
  const [file, contentType] = asset;
  return {body: readFileSync(path.join(__dirname, "..", file)), contentType};
}

module.exports = {uiAsset};
