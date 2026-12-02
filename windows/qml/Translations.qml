import QtQuick

// Minimal stand-in for Omarchy's Commons.Translations: flat JSON catalogs from
// the shared i18n/ directory, following the system language with fallback
// to the base language and then English (missing strings fall back to keys).
QtObject {
  id: root

  readonly property string language: String(Qt.locale().name || "en").replace("_", "-")
  readonly property string baseLanguage: language.split("-")[0]

  readonly property var strings: {
    var merged = ({})
    var codes = ["en", baseLanguage, language]
    for (var i = 0; i < codes.length; i++) {
      if (i > 0 && codes[i] === codes[i - 1]) continue
      var layer = parseCatalog(host.readCatalog(codes[i]))
      for (var key in layer) merged[key] = layer[key]
    }
    return merged
  }

  function parseCatalog(raw) {
    try {
      var parsed = JSON.parse(raw || "{}")
      return (parsed && typeof parsed === "object" && !Array.isArray(parsed)) ? parsed : ({})
    } catch (e) {
      return ({})
    }
  }

  function t(key, fallback) {
    var value = root.strings[key]
    if (value && typeof value === "object") value = value.other
    if (typeof value === "string" && value.length > 0) return value
    return fallback !== undefined ? fallback : key
  }

  // Locale-aware number formatting; integers print without decimals.
  function formatNumber(value, decimals) {
    var n = Number(value)
    if (!isFinite(n)) n = 0
    var places = decimals !== undefined ? decimals : (Math.round(n) === n ? 0 : 1)
    return n.toLocaleString(Qt.locale(), "f", places)
  }
}
