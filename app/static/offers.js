// Step 3: switch row inputs on and off to match the status.
// Disabled inputs are not submitted; the server ignores them anyway, so the page
// also works without JavaScript.
(function () {
  function sync(row) {
    var status = row.querySelector('[data-field="status"]').value;
    var price = row.querySelector('[data-field="price"]');
    price.disabled = status !== "received";
    row.querySelector('[data-field="received_at"]').disabled = status === "pending";
    row.querySelector('[data-field="notes"]').disabled = status === "pending";
    if (status === "received" && document.activeElement === row.querySelector('[data-field="status"]')) {
      price.focus();
    }
  }
  document.querySelectorAll("[data-offer-row]").forEach(function (row) {
    sync(row);
    row.querySelector('[data-field="status"]').addEventListener("change", function () { sync(row); });
  });
})();
