const kind = document.querySelector("[name=kind]");
const deposit = document.querySelector("#deposit");

const update = () => {
  deposit.hidden = deposit.disabled = kind.value !== "Deposit";
};
kind.addEventListener("change", update);
update();
