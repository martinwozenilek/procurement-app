// Apply list filters as soon as a select or checkbox changes, so the "Filter"
// button is not needed. Text search is applied with Enter or when leaving the field.
// Without JavaScript the button stays and the form works as a plain GET form.
document.querySelectorAll("form[data-auto-submit]").forEach((form) => {
  form.addEventListener("change", () => form.requestSubmit());
  form.querySelectorAll("button[type=submit]").forEach((button) => { button.hidden = true; });
});
