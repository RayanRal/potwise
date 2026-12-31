for (const tooltip of document.querySelectorAll(".tooltip")) {
  const figure = tooltip.parentElement;
  for (const column of figure.querySelectorAll(".column")) {
    const show = () => {
      const title = document.createElement("strong");
      title.textContent = column.dataset.title;
      tooltip.replaceChildren(title, document.createTextNode(`\n${column.dataset.lines.trim()}`));
      tooltip.hidden = false;
      const box = column.getBoundingClientRect();
      const frame = figure.getBoundingClientRect();
      const middle = box.left - frame.left + box.width / 2 - tooltip.offsetWidth / 2;
      tooltip.style.left = `${Math.max(0, Math.min(middle, frame.width - tooltip.offsetWidth))}px`;
    };
    const hide = () => (tooltip.hidden = true);
    column.addEventListener("pointerenter", show);
    column.addEventListener("pointerleave", hide);
    column.addEventListener("focus", show);
    column.addEventListener("blur", hide);
  }
}
