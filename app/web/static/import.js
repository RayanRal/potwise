for (const fields of document.querySelectorAll(".new-account")) {
  const account = fields.parentElement.querySelector("select");
  const update = () => {
    fields.hidden = fields.disabled = Boolean(account?.value);
  };
  account?.addEventListener("change", update);
  update();
}
