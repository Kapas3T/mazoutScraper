(() => {
  "use strict";

  // Interface texts in the page's language (filled by the server from i18n.py).
  const T = JSON.parse(document.getElementById("i18n")?.textContent || "{}");

  // ------------------------------------------------------------- rules: typing a value ticks its box
  document.querySelectorAll(".rule").forEach((rule) => {
    const box = rule.querySelector(".rule-check input");
    rule.querySelectorAll(".rule-params input, .rule-params select").forEach((el) => {
      el.addEventListener(el.tagName === "SELECT" ? "change" : "input", () => {
        if (el.value.trim() !== "") box.checked = true;
      });
    });
  });

  // ------------------------------------------------------------- current price next to the threshold
  const form = document.querySelector("[data-alert-form]");
  const pricesEl = document.getElementById("alert-prices");
  const hint = document.getElementById("price-hint");
  if (form && pricesEl && hint) {
    const prices = JSON.parse(pricesEl.textContent);
    const threshold = form.elements.threshold;
    const update = () => {
      const key = ["location", "product", "quantity"].map((name) => form.elements[name].value).join("|");
      const price = prices[key];
      hint.textContent = price === undefined
        ? T.js_alert_price_none
        : T.js_alert_price_now.replace("{price}", price.toFixed(2));
      threshold.placeholder = price === undefined ? "" : price.toFixed(2);
    };
    form.querySelectorAll("[data-price-key]").forEach((el) => el.addEventListener("change", update));
  }

  // ------------------------------------------------------------- delete: ask first
  document.querySelectorAll("form[data-confirm-delete]").forEach((f) => {
    f.addEventListener("submit", (e) => {
      if (!window.confirm(T.js_alert_delete)) e.preventDefault();
    });
  });
})();
