// Kept in a separate file (no inline JavaScript) so the Content-Security-Policy
// can block any script that doesn't come from this site.
document.querySelectorAll("[data-pct]").forEach(function (bar) {
  bar.style.width = Math.max(0, Math.min(100, parseFloat(bar.dataset.pct) || 0)) + "%";
});
document.querySelectorAll("form.confirm-delete").forEach(function (form) {
  form.addEventListener("submit", function (event) {
    if (!confirm("Delete this expense?")) event.preventDefault();
  });
});
