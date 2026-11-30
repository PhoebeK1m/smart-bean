const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { test } = require("node:test");

test("weather renders temperature, condition and range without an icon", () => {
  const html = fs.readFileSync("app/static/index.html", "utf8");
  assert.doesNotMatch(html, /weather-symbol/);
  const source = fs.readFileSync("app/static/js/app.js", "utf8");
  const code = source.slice(source.indexOf("  function renderWeather()"), source.indexOf("  async function refreshWeather()"));
  const elements = new Map(["weather-temp", "weather-condition", "weather-hilo"].map(id => [id, {}]));
  const context = vm.createContext({
    document: { getElementById: id => elements.get(id) },
    state: { weather: { available: true, temperature: 70.4, condition: "Clear", high: 75.2, low: 50.1 } },
  });
  vm.runInContext(code, context);
  context.renderWeather();
  assert.equal(elements.get("weather-temp").textContent, "70°");
  assert.equal(elements.get("weather-condition").textContent, "CLEAR");
  assert.equal(elements.get("weather-hilo").textContent, "H 75°  L 50°");
  context.state.weather = { available: false };
  context.renderWeather();
  assert.equal(elements.get("weather-temp").textContent, "--°");
  assert.equal(elements.get("weather-condition").textContent, "WEATHER UNAVAILABLE");
  assert.equal(elements.get("weather-hilo").textContent, "");
});
