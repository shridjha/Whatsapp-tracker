// The only script: when a tap opens a page, light up what was tapped and run the line at the top until the page comes.
(() => {
  const root = document.documentElement;
  const going = (tapped) => { root.classList.add("k-going"); if (tapped) tapped.classList.add("k-tapped"); };
  addEventListener("click", (e) => {
    const link = e.target.closest("a[href]");
    if (link && !e.defaultPrevented && !e.ctrlKey && !e.metaKey && !e.shiftKey) going(link);
  });
  addEventListener("submit", (e) => { if (!e.defaultPrevented) going(e.submitter); });
  addEventListener("pageshow", () => {  // also when "back" shows this page again as it was left
    root.classList.remove("k-going");
    document.querySelectorAll(".k-tapped").forEach((el) => el.classList.remove("k-tapped"));
  });
})();
