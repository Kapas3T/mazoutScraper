(() => {
  "use strict";

  // Interface texts in the page's language (filled by the server from i18n.py).
  const T = JSON.parse(document.getElementById("i18n")?.textContent || "{}");

  // ------------------------------------------------------------- filters: apply on change
  const filters = document.getElementById("filters");
  filters?.addEventListener("change", (e) => {
    if (e.target.matches("[data-autosubmit]")) filters.submit();
  });

  // ------------------------------------------------------------- "Near me"
  const nearBtn = document.getElementById("near-me");
  const fallback = document.getElementById("near-fallback");
  const nearMsg = document.getElementById("near-msg");

  function askPostalCode(message) {
    nearMsg.textContent = message;
    fallback.hidden = false;
    fallback.querySelector("input[name=near]").focus();
  }

  nearBtn?.addEventListener("click", () => {
    if (!("geolocation" in navigator) || !window.isSecureContext) {
      askPostalCode(T.js_geo_insecure);
      return;
    }
    const label = nearBtn.innerHTML;
    nearBtn.disabled = true;
    nearBtn.textContent = T.js_locating;
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        // Two decimals (~1 km) is plenty to pick the nearest postal code.
        const url = new URL(window.location.href);
        url.search = "";
        for (const name of ["product", "quantity", "range", "lang"]) {
          const field = filters.elements[name];
          const value = field instanceof RadioNodeList ? field.value : field?.value;
          if (value) url.searchParams.set(name, value);
        }
        url.searchParams.set("near", `${pos.coords.latitude.toFixed(2)},${pos.coords.longitude.toFixed(2)}`);
        window.location.assign(url);
      },
      (err) => {
        nearBtn.disabled = false;
        nearBtn.innerHTML = label;
        askPostalCode(err.code === err.PERMISSION_DENIED ? T.js_geo_denied : T.js_geo_unavailable);
      },
      { timeout: 10000, maximumAge: 10 * 60 * 1000 },
    );
  });

  // ------------------------------------------------------------- sortable tables
  const collator = new Intl.Collator(undefined, { sensitivity: "base", numeric: true });

  document.querySelectorAll("table.sortable").forEach((table) => {
    const headers = [...table.tHead.rows[0].cells];
    headers.forEach((th, col) => {
      const button = th.querySelector("button");
      if (!button) return;
      button.addEventListener("click", () => {
        const numeric = button.dataset.type === "num";
        const current = th.getAttribute("aria-sort");
        // First click: numbers low→high, text A→Z; next click flips.
        const dir = current === "ascending" ? "descending" : "ascending";
        headers.forEach((h) => h.setAttribute("aria-sort", "none"));
        th.setAttribute("aria-sort", dir);

        const sign = dir === "ascending" ? 1 : -1;
        const body = table.tBodies[0];
        const rows = [...body.rows];
        const value = (row) => row.cells[col].dataset.value ?? row.cells[col].textContent.trim();
        rows.sort((a, b) => {
          const va = value(a), vb = value(b);
          if (va === "" || vb === "") return (va === "") - (vb === "");   // blanks always last
          const cmp = numeric ? parseFloat(va) - parseFloat(vb) : collator.compare(va, vb);
          return cmp * sign;
        });
        body.append(...rows);
      });
    });
  });

  // ------------------------------------------------------------- chart
  const canvas = document.getElementById("price-chart");
  const dataEl = document.getElementById("chart-data");
  if (!canvas || !dataEl) return;
  if (typeof Chart === "undefined") {
    canvas.parentElement.hidden = true;
    document.getElementById("chart-fallback").hidden = false;
    return;
  }

  const data = JSON.parse(dataEl.textContent);
  const css = getComputedStyle(document.documentElement);
  const v = (name) => css.getPropertyValue(name).trim();
  const ink = v("--text-primary"), ink2 = v("--text-secondary");
  const surface = v("--surface-1"), grid = v("--gridline"), axis = v("--axis");
  const colorOf = (s) => (s.slot === null ? v("--series-other") : v(`--series-${s.slot + 1}`));

  const allPoints = data.series.flatMap((s) => s.points);
  const xMin = data.since ?? Math.min(...allPoints.map((p) => p[0]));
  const xMax = Math.max(data.now, ...allPoints.map((p) => p[0]));

  // Ticks on round local times (every 1/2/3/6/12 h, 1/2/7/14 days…), not wherever the range starts.
  const HOUR = 3.6e6, DAY = 24 * HOUR;
  const steps = [HOUR, 2 * HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR, DAY, 2 * DAY, 7 * DAY, 14 * DAY, 30 * DAY, 91 * DAY];
  const tickStep = steps.find((s) => (xMax - xMin) / s <= 8) ?? steps[steps.length - 1];
  const tzOffset = (ms) => {            // local wall-clock time minus UTC, in ms, for data.tz
    const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
      timeZone: data.tz, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric",
      hour: "numeric", minute: "numeric", second: "numeric",
    }).formatToParts(ms).map((x) => [x.type, x.value]));
    return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) - Math.floor(ms / 1000) * 1000;
  };
  const roundTicks = () => {
    const off = tzOffset(xMin);
    const ticks = [];
    for (let t = Math.ceil((xMin + off) / tickStep) * tickStep - off; t <= xMax; t += tickStep) ticks.push({ value: t });
    return ticks;
  };

  // Break a line where a vendor had no offer for a while, instead of drawing straight across.
  const withGaps = (points) => {
    const diffs = points.slice(1).map((p, i) => p[0] - points[i][0]).sort((a, b) => a - b);
    const usual = diffs.length ? diffs[Math.floor(diffs.length / 2)] : 0;
    const out = [];
    points.forEach(([x, y], i) => {
      if (i && usual && x - points[i - 1][0] > 2.5 * usual) out.push({ x: (x + points[i - 1][0]) / 2, y: null });
      out.push({ x, y });
    });
    return out;
  };

  const fmtTick = new Intl.DateTimeFormat(T.locale || "en-GB", tickStep < DAY
    ? { timeZone: data.tz, hour: "2-digit", minute: "2-digit" }
    : { timeZone: data.tz, day: "numeric", month: "short" });
  const fmtFull = new Intl.DateTimeFormat(T.locale || "en-GB", {
    timeZone: data.tz, weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
  });

  const font = { family: getComputedStyle(document.body).fontFamily, size: 12 };
  const directLabels = data.series.length <= 4;   // ≤ 4 series: label line ends as well as the legend
  const shortName = (name) => (name.length > 30 ? name.slice(0, 29) + "…" : name);
  const labelOf = (s) => s.label || s.vendor;

  // Room on the right for the direct labels.
  let labelRoom = 8;
  if (directLabels) {
    const ctx = document.createElement("canvas").getContext("2d");
    ctx.font = `${font.size}px ${font.family}`;
    // 8px gap + 10px colour key + text + 8px margin (see endLabels below).
    labelRoom = 26 + Math.ceil(Math.max(...data.series.map((s) => ctx.measureText(shortName(labelOf(s))).width)));
  }

  const datasets = data.series.map((s) => {
    const color = colorOf(s);
    const few = s.points.length <= 24;          // sparse data: show 8px markers so single points are visible
    return {
      label: labelOf(s),
      data: withGaps(s.points),
      borderDash: s.dashed ? [6, 4] : [],
      borderColor: color,
      backgroundColor: color,
      borderWidth: 2,
      pointRadius: few ? 4 : 0,
      pointHoverRadius: 5,
      pointBorderColor: surface,                // 2px surface ring on overlapping markers
      pointBorderWidth: 2,
      pointHitRadius: 12,
      tension: 0,
    };
  });

  // Vertical hairline under the tooltip.
  const crosshair = {
    id: "crosshair",
    afterDatasetsDraw(chart) {
      const active = chart.tooltip?.getActiveElements();
      if (!active?.length) return;
      const { ctx, chartArea } = chart;
      const x = active[0].element.x;
      ctx.save();
      ctx.strokeStyle = axis;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, chartArea.top);
      ctx.lineTo(x, chartArea.bottom);
      ctx.stroke();
      ctx.restore();
    },
  };

  // Vendor names at the end of each line, nudged apart so they never overlap.
  const endLabels = {
    id: "endLabels",
    afterDatasetsDraw(chart) {
      if (!directLabels) return;
      const { ctx, chartArea } = chart;
      const items = chart.data.datasets.map((ds, i) => {
        const meta = chart.getDatasetMeta(i);
        const last = meta.data[meta.data.length - 1];
        return last && !meta.hidden
          ? { y: last.y, x: last.x, text: shortName(ds.label), color: ds.borderColor, dashed: (ds.borderDash || []).length > 0 }
          : null;
      }).filter(Boolean).sort((a, b) => a.y - b.y);
      const gap = 15;
      for (let i = 1; i < items.length; i++) items[i].y = Math.max(items[i].y, items[i - 1].y + gap);
      const overflow = items.length ? items[items.length - 1].y - chartArea.bottom : 0;
      if (overflow > 0) items.forEach((it) => (it.y -= overflow));
      ctx.save();
      ctx.font = `${font.size}px ${font.family}`;
      ctx.textBaseline = "middle";
      const x = chartArea.right + 8;
      for (const it of items) {
        ctx.strokeStyle = it.color;             // short colour key carries identity (dashed = Premium)…
        ctx.lineWidth = 2;
        ctx.setLineDash(it.dashed ? [3, 2] : []);
        ctx.beginPath(); ctx.moveTo(x, it.y); ctx.lineTo(x + 8, it.y); ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = ink;                    // …the name itself stays in text ink
        ctx.fillText(it.text, x + 10, it.y);
      }
      ctx.restore();
    },
  };

  new Chart(canvas, {
    type: "line",
    data: { datasets },
    plugins: [crosshair, endLabels],
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      layout: { padding: { right: labelRoom, top: 4 } },
      interaction: { mode: "nearest", axis: "x", intersect: false },
      scales: {
        x: {
          type: "linear",
          min: xMin,
          max: xMax,
          grid: { display: false },
          border: { color: axis },
          afterBuildTicks: (scale) => { scale.ticks = roundTicks(); },
          ticks: { color: ink2, font, maxRotation: 0, autoSkip: false, callback: (val) => fmtTick.format(val) },
        },
        y: {
          grace: "8%",
          grid: { color: grid },
          border: { display: false },
          title: { display: true, text: T.js_y_axis, color: ink2, font },
          ticks: { color: ink2, font, maxTicksLimit: 6, callback: (val) => val.toFixed(2) },
        },
      },
      plugins: {
        legend: {
          position: "top",
          align: "start",
          labels: {
            color: ink2, font, usePointStyle: true, pointStyle: "line", boxWidth: 22,
            // Legend line in the series colour (the default uses the white marker ring), dashed for Premium.
            generateLabels: (chart) => Chart.defaults.plugins.legend.labels.generateLabels(chart).map((item) => {
              const ds = chart.data.datasets[item.datasetIndex];
              return { ...item, strokeStyle: ds.borderColor, fillStyle: ds.borderColor, lineWidth: 2, lineDash: ds.borderDash || [] };
            }),
          },
        },
        tooltip: {
          backgroundColor: surface,
          titleColor: ink,
          bodyColor: ink,
          borderColor: axis,
          borderWidth: 1,
          padding: 10,
          boxPadding: 4,
          usePointStyle: true,
          titleFont: { ...font, weight: "600" },
          bodyFont: font,
          itemSort: (a, b) => a.parsed.y - b.parsed.y,
          callbacks: {
            title: (items) => (items.length ? fmtFull.format(items[0].parsed.x) : ""),
            label: (item) => ` ${item.dataset.label}: CHF ${item.parsed.y.toFixed(2)} / 100 L`,
          },
        },
      },
    },
  });
})();
