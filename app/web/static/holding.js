const kind = document.querySelector("[name=kind]");
const deposit = document.querySelector("#deposit");

const update = () => {
  deposit.hidden = deposit.disabled = kind.value !== "Deposit";
};
kind.addEventListener("change", update);
kind.addEventListener("change", () => {
  document.querySelector("[name=counts]").value = String(kind.value !== "Pension");
});
update();
