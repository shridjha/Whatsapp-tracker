// The only script. When a tap opens a page, light up what was tapped and run the line at the top until the page comes.
// On Month, By category and By day show one at a time. The ring opens or closes By category; the box beside the
// comparison always opens By day. Both bring what they opened into view.
(() => {
  const root = document.documentElement;
  const going = (tapped) => { root.classList.add("k-going"); if (tapped) tapped.classList.add("k-tapped"); };
  const show = (tab, open) => document.querySelectorAll("[name=view]").forEach((t) => { t.checked = open && t === tab; });
  addEventListener("change", (e) => { if (e.target.name === "view") show(e.target, e.target.checked); });
  addEventListener("click", (e) => {
    const opener = e.target.closest("[data-opens]");
    if (opener) {
      e.preventDefault();
      const tab = document.getElementById(opener.dataset.opens);
      const open = opener.matches("a") || !tab.checked;
      show(tab, open);
      if (open) { tab.focus({ preventScroll: true }); tab.closest("fieldset").scrollIntoView(); }
      return;
    }
    const link = e.target.closest("a[href]");
    if (link && !e.defaultPrevented && !e.ctrlKey && !e.metaKey && !e.shiftKey) going(link);
  });
  addEventListener("submit", (e) => { if (!e.defaultPrevented) going(e.submitter); });
  addEventListener("pageshow", () => {  // also when "back" shows this page again as it was left
    root.classList.remove("k-going");
    document.querySelectorAll(".k-tapped").forEach((el) => el.classList.remove("k-tapped"));
  });
})();
