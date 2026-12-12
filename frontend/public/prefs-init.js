(function () {
  try {
    var docEl = document.documentElement;
    var lang = window.localStorage.getItem("skillbridge_lang");
    docEl.lang = lang === "ta" ? "ta" : "en";
  } catch (_e) {
    // Ignore restricted storage environments
  }
})();
