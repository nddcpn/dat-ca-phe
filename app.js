// Đạt Cà Phê — Gia Lai Coffee Companion
// Price data lives in data/prices.json. The most recent entry is the current price.
const STAGES = [
  { name: "Bloom — Ủ nở", seconds: 30, desc: "Pour 30 ml of hot water (92–96°C) over 25 g of coffee. Wait — the grounds bloom and release gas." },
  { name: "Slow drip — Nhỏ giọt", seconds: 240, desc: "Add the remaining water to about 100 ml total. Let it drip slowly through the phin. Do not press the filter down hard." },
  { name: "Finish — Thưởng thức", seconds: 30, desc: "Drip should be nearly done. Stir, pour over ice if you like, and enjoy — cà phê phin, Gia Lai style." },
];

async function loadPrices() {
  const el = document.getElementById("priceValue");
  const dateEl = document.getElementById("priceDate");
  const tableBody = document.querySelector("#priceTable tbody");
  try {
    const res = await fetch("data/prices.json");
    if (!res.ok) throw new Error("prices.json not found (HTTP " + res.status + ")");
    const data = await res.json();
    const prices = data.prices || [];
    if (!prices.length) throw new Error("No prices in prices.json yet.");
    const latest = prices[prices.length - 1];
    el.textContent = Number(latest.price_vnd_per_kg).toLocaleString("vi-VN") + " đ/kg";
    dateEl.textContent = "Giá ngày " + latest.date + " — " + (data.commodity || "Gia Lai robusta");
    tableBody.innerHTML = "";
    prices.slice().reverse().forEach((p) => {
      const tr = document.createElement("tr");
      [p.date, Number(p.price_vnd_per_kg).toLocaleString("vi-VN") + " đ/kg", p.note || ""].forEach((v) => {
        const td = document.createElement("td");
        td.textContent = v;
        tr.appendChild(td);
      });
      tableBody.appendChild(tr);
    });
  } catch (err) {
    el.textContent = "—";
    dateEl.textContent = "Could not load the price. Open this page from the project folder so data/prices.json can be read.";
    dateEl.classList.add("error");
    console.error(err);
  }
}

// --- Phin timer ---
let stageIndex = 0;
let remaining = STAGES[0].seconds;
let intervalId = null;

const timeEl = document.getElementById("time");
const stageNameEl = document.getElementById("stageName");
const stageDescEl = document.getElementById("stageDesc");
const progressEl = document.getElementById("progressBar");
const startBtn = document.getElementById("startBtn");
const pauseBtn = document.getElementById("pauseBtn");
const resetBtn = document.getElementById("resetBtn");

function fmt(s) {
  return String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
}
function totalSeconds() { return STAGES.reduce((a, s) => a + s.seconds, 0); }
function elapsedSeconds() {
  let e = 0;
  for (let i = 0; i < stageIndex; i++) e += STAGES[i].seconds;
  return e + (STAGES[stageIndex].seconds - remaining);
}
function renderTimer() {
  timeEl.textContent = fmt(remaining);
  stageNameEl.textContent = "Stage " + (stageIndex + 1) + " of " + STAGES.length + ": " + STAGES[stageIndex].name;
  stageDescEl.textContent = STAGES[stageIndex].desc;
  progressEl.style.width = Math.round((elapsedSeconds() / totalSeconds()) * 100) + "%";
  startBtn.disabled = intervalId !== null;
  pauseBtn.disabled = intervalId === null;
}
function tick() {
  if (remaining > 0) { remaining--; renderTimer(); return; }
  if (stageIndex < STAGES.length - 1) { stageIndex++; remaining = STAGES[stageIndex].seconds; renderTimer(); return; }
  clearInterval(intervalId); intervalId = null;
  stageNameEl.textContent = "Done — Xong rồi! ☕";
  stageDescEl.textContent = "Your phin coffee is ready. Stir and enjoy.";
  renderTimer();
}
startBtn.addEventListener("click", () => {
  if (intervalId !== null) return;
  intervalId = setInterval(tick, 1000);
  renderTimer();
});
pauseBtn.addEventListener("click", () => {
  if (intervalId === null) return;
  clearInterval(intervalId); intervalId = null;
  renderTimer();
});
resetBtn.addEventListener("click", () => {
  if (intervalId !== null) { clearInterval(intervalId); intervalId = null; }
  stageIndex = 0; remaining = STAGES[0].seconds;
  renderTimer();
});

loadPrices();
renderTimer();
