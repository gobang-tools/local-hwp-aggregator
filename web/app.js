(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const STATE = {
    presets: [],
    activePresetId: "public_report_standard",
    orgPresets: [],
    activeDivisionId: "",
    customProfile: null,
    files: [], // [{id, dept_name, name, content_b64, report}]
    activeFileIndex: 0,
    acceptedSuggestions: new Set(),
  };

  const EDITABLE_ROLES = [
    "box",
    "circle_bracket",
    "dash",
    "note",
    "table_header",
    "table_body",
  ];
  const FONT_CHOICES = ["HY헤드라인M", "HY울릉도M", "휴먼명조", "맑은 고딕", "함초롬바탕"];

  function setBanner(msg, isError = false) {
    const el = $("status-banner");
    if (!msg) {
      el.hidden = true;
      el.textContent = "";
      el.classList.remove("error");
      return;
    }
    el.hidden = false;
    el.textContent = msg;
    el.classList.toggle("error", Boolean(isError));
  }

  function arrayBufferToBase64(buf) {
    const bytes = new Uint8Array(buf);
    const chunk = 0x8000;
    let binary = "";
    for (let i = 0; i < bytes.length; i += chunk) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(binary);
  }

  async function apiJson(url, options = {}) {
    const res = await fetch(url, options);
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || `요청 실패 (${res.status})`);
    }
    return data;
  }

  async function apiDownload(url, payload, fallbackName) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.error || `내려받기 실패 (${res.status})`);
    }
    const blob = await res.blob();
    let filename = fallbackName;
    const cd = res.headers.get("Content-Disposition") || "";
    const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
    if (m) {
      try {
        filename = decodeURIComponent(m[1]);
      } catch (_) {}
    }
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => {
      URL.revokeObjectURL(a.href);
      a.remove();
    }, 1000);
  }

  function getActivePresetObj() {
    if (STATE.customProfile && STATE.activePresetId === "custom_extracted") {
      return STATE.customProfile;
    }
    return STATE.presets.find((p) => p.preset_id === STATE.activePresetId) || STATE.presets[0];
  }

  function renderPresetSelect() {
    const sel = $("preset-select");
    sel.innerHTML = "";
    for (const p of STATE.presets) {
      const opt = document.createElement("option");
      opt.value = p.preset_id;
      opt.textContent = p.name;
      sel.appendChild(opt);
    }
    if (STATE.customProfile) {
      const opt = document.createElement("option");
      opt.value = "custom_extracted";
      opt.textContent = STATE.customProfile.name;
      sel.appendChild(opt);
    }
    sel.value = STATE.activePresetId;
    const active = getActivePresetObj();
    $("preset-desc").textContent = active ? active.description : "";
    renderRulesGrid(active);
    renderLockedTemplateSummary(active);
  }

  function renderLockedTemplateSummary(preset) {
    const box = $("locked-summary-badges");
    if (!box || !preset) return;
    box.innerHTML = "";
    const pg = preset.page_layout || {};
    const th = preset.table_theme || {};
    const hf = preset.header_footer || {};
    const bls = preset.body_line_spacing || 150;
    const tls = preset.table_line_spacing || 130;
    $("opt-body-ls").value = String(bls);
    $("opt-table-ls").value = String(tls);

    const isLand = pg.landscape === "NARROWLY" || Number(pg.width || 0) > Number(pg.height || 0);
    const pills = [
      { text: `${isLand ? "A4 가로" : "A4 세로"} (폭 ${pg.content_width || 48190})` },
      { text: `여백 좌${Math.round((pg.left || 5669) / 283.465)}/우${Math.round((pg.right || 5669) / 283.465)}mm` },
      { text: `표 헤더 ${th.header_fill || "#D9D9D9"}`, swatch: th.header_fill || "#D9D9D9" },
      { text: `배너 ${th.banner_fill || "#DFE6F7"}`, swatch: th.banner_fill || "#DFE6F7" },
      { text: th.open_sides === false ? "닫힌 테두리" : "좌우 열린 표" },
    ];
    if (hf.has_page_num) pills.push({ text: "쪽번호 자동" });
    if (hf.header_text) pills.push({ text: `머리글: ${String(hf.header_text).slice(0, 14)}` });

    for (const item of pills) {
      const span = document.createElement("span");
      span.className = "locked-pill";
      if (item.swatch) {
        const sw = document.createElement("span");
        sw.className = "locked-swatch";
        sw.style.background = item.swatch;
        span.appendChild(sw);
      }
      span.appendChild(document.createTextNode(item.text));
      box.appendChild(span);
    }
  }

  function renderRulesGrid(preset) {
    const grid = $("rules-grid");
    grid.innerHTML = "";
    if (!preset || !preset.rules) return;
    for (const role of EDITABLE_ROLES) {
      const rule = preset.rules[role];
      if (!rule) continue;
      const row = document.createElement("div");
      row.className = "rule-row";
      row.dataset.role = role;

      const label = document.createElement("span");
      label.textContent = rule.label;

      const fontSel = document.createElement("select");
      fontSel.className = "rule-font";
      const allFonts = Array.from(new Set([...FONT_CHOICES, rule.font]));
      for (const f of allFonts) {
        const o = document.createElement("option");
        o.value = f;
        o.textContent = f;
        if (f === rule.font) o.selected = true;
        fontSel.appendChild(o);
      }

      const sizeInput = document.createElement("input");
      sizeInput.type = "number";
      sizeInput.className = "rule-size";
      sizeInput.step = "0.5";
      sizeInput.min = "8";
      sizeInput.max = "30";
      sizeInput.value = String(rule.size_pt);

      row.appendChild(label);
      row.appendChild(fontSel);
      row.appendChild(sizeInput);
      grid.appendChild(row);
    }
  }

  function collectCustomRules() {
    const out = {};
    const rows = $("rules-grid").querySelectorAll(".rule-row");
    rows.forEach((row) => {
      const role = row.dataset.role;
      const font = row.querySelector(".rule-font").value;
      const sizePt = parseFloat(row.querySelector(".rule-size").value || "15");
      out[role] = { font, size_pt: isFinite(sizePt) ? sizePt : 15.0 };
    });
    return out;
  }

  function buildPayload(extra = {}) {
    const bodyLs = parseInt($("opt-body-ls").value || "150", 10);
    const tableLs = parseInt($("opt-table-ls").value || "130", 10);
    return {
      preset_id: STATE.activePresetId === "custom_extracted" ? "public_report_standard" : STATE.activePresetId,
      custom_profile: STATE.activePresetId === "custom_extracted" && STATE.customProfile ? STATE.customProfile : null,
      custom_rules: collectCustomRules(),
      options: {
        use_fixed_space: $("opt-fixed-space").checked,
        font_compat_mode: $("opt-font-compat").value || "legacy_mixed_hft",
        normalize_spacers: $("opt-normalize-spacers").checked,
        auto_fit_two_lines: $("opt-auto-fit-2lines").checked,
        convert_eumseumche: $("opt-convert-eumseumche").checked,
        body_line_spacing: isFinite(bodyLs) ? bodyLs : 150,
        table_line_spacing: isFinite(tableLs) ? tableLs : 130,
        report_title: $("merge-title").value.trim() || "2027년도 본사부서 업무보고",
        report_date: $("merge-date").value.trim() || "2026. 12.",
        division_name: $("merge-division").value.trim() || "본사 소관부서 취합본",
      },
      accepted_suggestions: Array.from(STATE.acceptedSuggestions),
      files: STATE.files.map((f) => ({
        name: f.name,
        dept_name: f.dept_name,
        content_b64: f.content_b64,
      })),
      ...extra,
    };
  }

  function guessDeptName(filename) {
    const stem = filename.replace(/\.(hwpx?|HWPX?)$/, "");
    const m = /_\(([^)]+)\)$/.exec(stem);
    if (m && m[1] !== "부서명") return m[1];
    const parts = stem.split(/[_\-]+/).filter((p) => p && !/^\d+$/.test(p) && !p.includes("업무보고") && !p.includes("양식"));
    return parts[0] || stem.slice(0, 24);
  }

  function renderFileList() {
    const ul = $("dept-list");
    ul.innerHTML = "";
    $("file-count-badge").textContent = `${STATE.files.length}개`;
    const hasFiles = STATE.files.length > 0;
    $("btn-analyze").disabled = !hasFiles;
    $("btn-clear-files").disabled = !hasFiles;
    $("btn-sort-org").disabled = !hasFiles || !STATE.activeDivisionId;

    const hasReports = hasFiles && STATE.files.every((f) => Boolean(f.report));
    $("btn-export-single").disabled = !hasReports;
    $("btn-open-single-hwp").disabled = !hasReports;
    $("btn-export-merged").disabled = !hasReports;
    $("btn-export-zip").disabled = !hasReports;
    $("btn-export-xlsx").disabled = !hasReports;
    $("btn-open-merged-hwp").disabled = !hasReports;

    STATE.files.forEach((f, idx) => {
      const li = document.createElement("li");
      li.className = "dept-item" + (idx === STATE.activeFileIndex ? " active" : "");

      const left = document.createElement("div");
      const nameInput = document.createElement("input");
      nameInput.className = "dept-name-input";
      nameInput.value = f.dept_name;
      nameInput.title = "부서명 수정";
      nameInput.addEventListener("change", () => {
        f.dept_name = nameInput.value.trim() || f.dept_name;
        if (f.report) f.report.dept_name = f.dept_name;
        renderTocPreview();
        renderActiveDeptSelect();
      });

      const meta = document.createElement("div");
      meta.className = "dept-meta";
      const fnameSpan = document.createElement("span");
      fnameSpan.textContent = f.name;
      meta.appendChild(fnameSpan);

      if (f.report) {
        const pill = document.createElement("span");
        pill.className = `status-pill status-${f.report.status}`;
        pill.textContent = `${f.report.status} · 교정 ${f.report.auto_fixed_count} / 경고 ${f.report.warning_count}`;
        meta.appendChild(pill);
      }

      left.appendChild(nameInput);
      left.appendChild(meta);

      const ctrls = document.createElement("div");
      ctrls.className = "dept-controls";

      const btnView = document.createElement("button");
      btnView.type = "button";
      btnView.className = "mini-btn";
      btnView.textContent = "보기";
      btnView.addEventListener("click", () => {
        STATE.activeFileIndex = idx;
        renderFileList();
        renderActivePreview();
      });

      const btnUp = document.createElement("button");
      btnUp.type = "button";
      btnUp.className = "mini-btn";
      btnUp.textContent = "↑";
      btnUp.disabled = idx === 0;
      btnUp.addEventListener("click", () => {
        if (idx === 0) return;
        const tmp = STATE.files[idx - 1];
        STATE.files[idx - 1] = STATE.files[idx];
        STATE.files[idx] = tmp;
        STATE.activeFileIndex = idx - 1;
        renderFileList();
        renderTocPreview();
        renderActiveDeptSelect();
      });

      const btnDown = document.createElement("button");
      btnDown.type = "button";
      btnDown.className = "mini-btn";
      btnDown.textContent = "↓";
      btnDown.disabled = idx === STATE.files.length - 1;
      btnDown.addEventListener("click", () => {
        if (idx >= STATE.files.length - 1) return;
        const tmp = STATE.files[idx + 1];
        STATE.files[idx + 1] = STATE.files[idx];
        STATE.files[idx] = tmp;
        STATE.activeFileIndex = idx + 1;
        renderFileList();
        renderTocPreview();
        renderActiveDeptSelect();
      });

      const btnDel = document.createElement("button");
      btnDel.type = "button";
      btnDel.className = "mini-btn";
      btnDel.textContent = "✕";
      btnDel.addEventListener("click", () => {
        STATE.files.splice(idx, 1);
        if (STATE.activeFileIndex >= STATE.files.length) {
          STATE.activeFileIndex = Math.max(0, STATE.files.length - 1);
        }
        renderFileList();
        renderAllReports();
      });

      ctrls.appendChild(btnView);
      ctrls.appendChild(btnUp);
      ctrls.appendChild(btnDown);
      ctrls.appendChild(btnDel);

      li.appendChild(left);
      li.appendChild(ctrls);
      ul.appendChild(li);
    });

    renderTocPreview();
    renderActiveDeptSelect();
  }

  function renderTocPreview() {
    const ol = $("toc-preview-list");
    ol.innerHTML = "";
    const romans = ["Ⅰ", "Ⅱ", "Ⅲ", "Ⅳ", "Ⅴ", "Ⅵ", "Ⅶ", "Ⅷ", "Ⅸ", "Ⅹ"];
    STATE.files.forEach((f, idx) => {
      const li = document.createElement("li");
      li.textContent = `${romans[idx] || idx + 1 + "."} ${f.dept_name} (${f.name})`;
      ol.appendChild(li);
    });
  }

  function renderActiveDeptSelect() {
    const sel = $("active-dept-select");
    const filterDept = $("audit-filter-dept");
    const prevFilter = filterDept.value || "all";
    sel.innerHTML = "";
    filterDept.innerHTML = '<option value="all">전체 부서</option>';
    STATE.files.forEach((f, idx) => {
      const o1 = document.createElement("option");
      o1.value = String(idx);
      o1.textContent = `${idx + 1}. ${f.dept_name}`;
      sel.appendChild(o1);

      const o2 = document.createElement("option");
      o2.value = f.dept_name;
      o2.textContent = f.dept_name;
      filterDept.appendChild(o2);
    });
    if (STATE.files.length > 0) {
      sel.value = String(STATE.activeFileIndex);
    }
    filterDept.value = prevFilter;
  }

  function renderActivePreview() {
    const container = $("a4-preview");
    const f = STATE.files[STATE.activeFileIndex];
    if (!f || !f.report || !f.report.preview) {
      $("active-dept-stats").textContent = "";
      container.innerHTML = '<div class="empty-state">왼쪽에서 부서 파일을 올리고 <strong>양식 검수 · 일괄 통일 실행</strong>을 눌러주세요.</div>';
      return;
    }

    const rep = f.report;
    $("active-dept-stats").textContent = `자동교정 ${rep.auto_fixed_count}건 · 경고 ${rep.warning_count}건 · 폰트: ${rep.fonts_after.join(", ")}`;

    const sheet = document.createElement("article");
    sheet.className = "a4-sheet";

    for (const blk of rep.preview.blocks) {
      if (blk.kind === "paragraph") {
        const pEl = document.createElement("div");
        const hasWarn = (blk.issues || []).some((it) => !it.auto_fixed);
        const hasFix = (blk.issues || []).some((it) => it.auto_fixed);
        pEl.className = "doc-para" + (hasWarn ? " has-warn" : hasFix ? " has-fix" : "");

        if (!blk.text.trim()) {
          pEl.innerHTML = "&nbsp;";
        } else {
          for (const rn of blk.runs || []) {
            const sp = document.createElement("span");
            sp.textContent = rn.text;
            const st = rn.style || {};
            sp.style.fontFamily = `"${st.font || "휴먼명조"}", "Malgun Gothic", sans-serif`;
            sp.style.fontSize = `${Math.max(10, Math.min(24, (st.size_pt || 15) * 0.95))}px`;
            if (st.bold) sp.style.fontWeight = "700";
            pEl.appendChild(sp);
          }
        }
        if (blk.issues && blk.issues.length > 0) {
          const note = document.createElement("span");
          note.className = "doc-para-note";
          note.textContent = blk.issues.map((it) => (it.auto_fixed ? `[교정] ${it.message}` : `[확인] ${it.message}`)).join(" | ");
          pEl.appendChild(note);
        }
        sheet.appendChild(pEl);
      } else if (blk.kind === "table") {
        const tbl = document.createElement("table");
        tbl.className = "doc-table";
        for (const rowCells of blk.grid_rows || []) {
          const tr = document.createElement("tr");
          for (const c of rowCells) {
            const cellEl = document.createElement(c.is_header ? "th" : "td");
            if (c.row_span > 1) cellEl.rowSpan = c.row_span;
            if (c.col_span > 1) cellEl.colSpan = c.col_span;
            const hasWarn = (c.issues || []).some((it) => !it.auto_fixed);
            const hasFix = (c.issues || []).some((it) => it.auto_fixed);
            if (hasWarn) cellEl.classList.add("has-warn");
            else if (hasFix) cellEl.classList.add("has-fix");
            cellEl.textContent = (c.paragraphs || []).map((p) => p.text).join("\n");
            tr.appendChild(cellEl);
          }
          tbl.appendChild(tr);
        }
        sheet.appendChild(tbl);
      }
    }

    container.innerHTML = "";
    container.appendChild(sheet);
  }

  function renderAuditTable() {
    const tbody = $("audit-tbody");
    const kindFilter = $("audit-filter-kind").value;
    const deptFilter = $("audit-filter-dept").value;
    tbody.innerHTML = "";

    let totalIssues = 0;
    let totalSug = 0;
    const rows = [];

    for (const f of STATE.files) {
      if (!f.report) continue;
      for (const it of f.report.issues || []) {
        totalIssues += 1;
        if (it.suggestion_id && !it.auto_fixed) totalSug += 1;
        if (kindFilter === "fixed" && !it.auto_fixed) continue;
        if (kindFilter === "warn" && it.auto_fixed) continue;
        if (deptFilter !== "all" && f.dept_name !== deptFilter) continue;
        rows.push({ dept: f.dept_name, item: it });
      }
    }

    $("audit-badge").textContent = String(totalIssues);
    $("btn-apply-suggestions").disabled = totalSug === 0;

    if (rows.length === 0) {
      tbody.innerHTML = '<tr><td colspan="7" class="empty-cell">조건에 해당하는 검수 내역이 없습니다.</td></tr>';
      return;
    }

    for (const { dept, item } of rows) {
      const tr = document.createElement("tr");

      const tdSel = document.createElement("td");
      if (item.suggestion_id && !item.auto_fixed) {
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = STATE.acceptedSuggestions.has(item.suggestion_id);
        cb.addEventListener("change", () => {
          if (cb.checked) STATE.acceptedSuggestions.add(item.suggestion_id);
          else STATE.acceptedSuggestions.delete(item.suggestion_id);
        });
        tdSel.appendChild(cb);
      } else {
        tdSel.textContent = item.auto_fixed ? "자동" : "확인";
      }

      const tdDept = document.createElement("td");
      tdDept.textContent = dept;

      const tdCat = document.createElement("td");
      const badge = document.createElement("span");
      badge.className = `status-pill status-${item.auto_fixed ? "FIXED" : "WARN"}`;
      badge.textContent = item.category;
      tdCat.appendChild(badge);

      const tdLoc = document.createElement("td");
      tdLoc.textContent = item.location || "-";

      const tdBefore = document.createElement("td");
      tdBefore.innerHTML = `<div class="diff-before"></div><span class="style-tag"></span>`;
      tdBefore.querySelector(".diff-before").textContent = item.before_text;
      tdBefore.querySelector(".style-tag").textContent = item.before_style;

      const tdAfter = document.createElement("td");
      tdAfter.innerHTML = `<div class="diff-after"></div><span class="style-tag"></span>`;
      tdAfter.querySelector(".diff-after").textContent = item.after_text;
      tdAfter.querySelector(".style-tag").textContent = item.after_style;

      const tdMsg = document.createElement("td");
      tdMsg.textContent = item.message;

      tr.appendChild(tdSel);
      tr.appendChild(tdDept);
      tr.appendChild(tdCat);
      tr.appendChild(tdLoc);
      tr.appendChild(tdBefore);
      tr.appendChild(tdAfter);
      tr.appendChild(tdMsg);
      tbody.appendChild(tr);
    }
  }

  function renderAllReports() {
    renderFileList();
    renderActivePreview();
    renderAuditTable();
  }

  async function runAnalyze() {
    if (STATE.files.length === 0) return;
    setBanner("부서 파일 파싱 및 양식 검수·통일 중...");
    try {
      const res = await apiJson("/api/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(buildPayload()),
      });
      res.departments.forEach((rep, idx) => {
        if (STATE.files[idx]) STATE.files[idx].report = rep;
      });
      const totalFix = res.departments.reduce((a, b) => a + b.auto_fixed_count, 0);
      const totalWarn = res.departments.reduce((a, b) => a + b.warning_count, 0);
      setBanner(`완료: ${res.departments.length}개 부서 문서 통일됨 (자동 교정 ${totalFix}건 · 확인 필요 경고 ${totalWarn}건)`);
      renderAllReports();
    } catch (err) {
      setBanner(err.message, true);
    }
  }

  async function addFiles(fileList) {
    const arr = Array.from(fileList || []);
    for (const file of arr) {
      const buf = await file.arrayBuffer();
      STATE.files.push({
        id: `${Date.now()}-${Math.random()}`,
        dept_name: guessDeptName(file.name),
        name: file.name,
        content_b64: arrayBufferToBase64(buf),
        report: null,
      });
    }
    renderFileList();
    if (STATE.files.length > 0) {
      await runAnalyze();
    }
  }

  function renderOrgPresets() {
    const sel = $("org-preset-select");
    sel.innerHTML = "";
    const blank = document.createElement("option");
    blank.value = "";
    blank.textContent = "직접 정렬 (본부 프리셋 미선택)";
    sel.appendChild(blank);
    for (const div of STATE.orgPresets) {
      const opt = document.createElement("option");
      opt.value = div.division_id;
      opt.textContent = `${div.label} (${(div.departments || []).length}개 부서)`;
      sel.appendChild(opt);
    }
    sel.value = STATE.activeDivisionId;
    $("btn-sort-org").disabled = STATE.files.length === 0 || !STATE.activeDivisionId;
  }

  function renderMissingBanner(sortRes) {
    const el = $("org-missing-banner");
    if (!sortRes || !sortRes.division_id) {
      el.hidden = true;
      el.textContent = "";
      el.classList.remove("warn", "ok");
      return;
    }
    const missing = sortRes.missing_departments || [];
    const submitted = sortRes.submitted_count || 0;
    const expected = sortRes.expected_count || 0;
    el.hidden = false;
    el.classList.remove("warn", "ok");
    if (missing.length > 0) {
      el.classList.add("warn");
      el.textContent = `직제 정렬 완료 (${submitted}/${expected}개 제출) · 누락 부서 ${missing.length}곳: ${missing.join(", ")}`;
    } else {
      el.classList.add("ok");
      el.textContent = `직제 정렬 완료: ${sortRes.division_label} 전 부서(${submitted}/${expected}개) 누락 없음`;
    }
  }

  async function sortFilesByOrg() {
    if (!STATE.activeDivisionId || STATE.files.length === 0) return;
    try {
      const res = await apiJson("/api/sort-by-org", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          division_id: STATE.activeDivisionId,
          files: STATE.files.map((f) => ({ id: f.id, dept_name: f.dept_name, name: f.name })),
        }),
      });
      const byId = new Map(STATE.files.map((f) => [f.id, f]));
      const reordered = [];
      for (const item of res.sorted_items || []) {
        const orig = byId.get(item.id);
        if (orig) {
          orig.dept_name = item.dept_name || orig.dept_name;
          if (orig.report) orig.report.dept_name = orig.dept_name;
          reordered.push(orig);
        }
      }
      if (reordered.length === STATE.files.length) {
        STATE.files = reordered;
        STATE.activeFileIndex = 0;
      }
      renderMissingBanner(res);
      renderAllReports();
      setBanner(`직제 순 정렬 완료 (${res.division_label}: ${(res.sorted_items || []).map((x) => x.dept_name).join(" → ")})`);
      if (STATE.files.some((f) => Boolean(f.report))) {
        await runAnalyze();
      }
    } catch (err) {
      setBanner(err.message, true);
    }
  }

  async function init() {
    try {
      const [presetsData, orgData, hancomData] = await Promise.all([
        apiJson("/api/presets"),
        apiJson("/api/org-presets"),
        apiJson("/api/hancom-status"),
      ]);
      STATE.presets = presetsData.presets || [];
      STATE.activePresetId = presetsData.default_preset_id || "public_report_standard";
      STATE.orgPresets = orgData.org_presets || [];
      renderPresetSelect();
      renderOrgPresets();

      const hb = $("hancom-badge");
      hb.textContent = hancomData.mode_label || "한컴오피스 상태";
    } catch (err) {
      setBanner(err.message, true);
    }

    $("org-preset-select").addEventListener("change", (e) => {
      STATE.activeDivisionId = e.target.value;
      const div = STATE.orgPresets.find((d) => d.division_id === STATE.activeDivisionId);
      $("btn-sort-org").disabled = STATE.files.length === 0 || !STATE.activeDivisionId;
      renderMissingBanner(null);
      if (div) {
        $("merge-division").value = div.label;
        if (div.default_preset_id && STATE.activePresetId !== "custom_extracted") {
          STATE.activePresetId = div.default_preset_id;
          renderPresetSelect();
        }
      }
    });

    $("btn-sort-org").addEventListener("click", sortFilesByOrg);
    $("opt-font-compat").addEventListener("change", () => {
      if (STATE.files.length > 0) runAnalyze();
    });
    $("opt-normalize-spacers").addEventListener("change", () => {
      if (STATE.files.length > 0) runAnalyze();
    });
    $("opt-auto-fit-2lines").addEventListener("change", () => {
      if (STATE.files.length > 0) runAnalyze();
    });
    $("opt-convert-eumseumche").addEventListener("change", () => {
      if (STATE.files.length > 0) runAnalyze();
    });

    $("preset-select").addEventListener("change", (e) => {
      STATE.activePresetId = e.target.value;
      const active = getActivePresetObj();
      $("preset-desc").textContent = active ? active.description : "";
      renderRulesGrid(active);
      renderLockedTemplateSummary(active);
      if (STATE.files.length > 0) runAnalyze();
    });
    $("opt-body-ls").addEventListener("change", () => {
      if (STATE.files.length > 0) runAnalyze();
    });
    $("opt-table-ls").addEventListener("change", () => {
      if (STATE.files.length > 0) runAnalyze();
    });

    $("template-file-input").addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      setBanner(`기준 양식(${file.name})에서 서식 규칙 추출 중...`);
      try {
        const buf = await file.arrayBuffer();
        const res = await apiJson("/api/extract-template-profile", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: file.name, content_b64: arrayBufferToBase64(buf) }),
        });
        STATE.customProfile = res.profile;
        STATE.activePresetId = "custom_extracted";
        renderPresetSelect();
        setBanner(`기준 양식 추출 완료: ${file.name}`);
        if (STATE.files.length > 0) await runAnalyze();
      } catch (err) {
        setBanner(err.message, true);
      } finally {
        e.target.value = "";
      }
    });

    const dz = $("dropzone");
    const dfInput = $("dept-files-input");
    dz.addEventListener("click", () => dfInput.click());
    dz.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        dfInput.click();
      }
    });
    dz.addEventListener("dragover", (e) => {
      e.preventDefault();
      dz.classList.add("dragover");
    });
    dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz.addEventListener("drop", (e) => {
      e.preventDefault();
      dz.classList.remove("dragover");
      addFiles(e.dataTransfer.files);
    });
    dfInput.addEventListener("change", (e) => {
      addFiles(e.target.files);
      e.target.value = "";
    });

    $("btn-load-division-demo").addEventListener("click", async () => {
      setBanner("기획경영본부 6개 부서(미정렬·비표준 상태) 실전 데모를 불러오는 중...");
      try {
        const res = await apiJson("/api/demo-division", { method: "POST" });
        STATE.activeDivisionId = res.division_id || "planning_hq";
        $("org-preset-select").value = STATE.activeDivisionId;
        const div = STATE.orgPresets.find((d) => d.division_id === STATE.activeDivisionId);
        if (div) $("merge-division").value = div.label;
        if (res.preset_id) {
          STATE.activePresetId = res.preset_id;
          renderPresetSelect();
        }
        $("opt-normalize-spacers").checked = true;
        renderMissingBanner(null);
        STATE.files = (res.files || []).map((f, idx) => ({
          id: `plan-${idx}`,
          dept_name: f.dept_name,
          name: f.name,
          content_b64: f.content_b64,
          report: null,
        }));
        STATE.activeFileIndex = 0;
        STATE.acceptedSuggestions.clear();
        await runAnalyze();
        setBanner("기획경영본부 6개 부서 불러오기 및 양식 통일 완료 — '직제 순 자동 정렬'을 눌러 직제 순으로 정렬해 보세요.");
      } catch (err) {
        setBanner(err.message, true);
      }
    });

    $("btn-load-demo").addEventListener("click", async () => {
      setBanner("데모 부서 3개 샘플을 불러오는 중...");
      try {
        const res = await apiJson("/api/demo-samples", { method: "POST" });
        renderMissingBanner(null);
        STATE.files = (res.files || []).map((f, idx) => ({
          id: `demo-${idx}`,
          dept_name: f.dept_name,
          name: f.name,
          content_b64: f.content_b64,
          report: null,
        }));
        STATE.activeFileIndex = 0;
        STATE.acceptedSuggestions.clear();
        await runAnalyze();
      } catch (err) {
        setBanner(err.message, true);
      }
    });

    $("btn-analyze").addEventListener("click", runAnalyze);
    $("btn-apply-suggestions").addEventListener("click", runAnalyze);
    $("btn-clear-files").addEventListener("click", () => {
      STATE.files = [];
      STATE.activeFileIndex = 0;
      STATE.acceptedSuggestions.clear();
      renderMissingBanner(null);
      setBanner("");
      renderAllReports();
    });

    $("active-dept-select").addEventListener("change", (e) => {
      STATE.activeFileIndex = parseInt(e.target.value, 10) || 0;
      renderFileList();
      renderActivePreview();
    });

    $("audit-filter-kind").addEventListener("change", renderAuditTable);
    $("audit-filter-dept").addEventListener("change", renderAuditTable);

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tab = btn.dataset.tab;
        document.querySelectorAll(".tab-btn").forEach((b) => {
          const active = b.dataset.tab === tab;
          b.classList.toggle("active", active);
          b.setAttribute("aria-selected", String(active));
        });
        document.querySelectorAll(".tab-panel").forEach((p) => {
          const active = p.id === `tab-${tab}`;
          p.classList.toggle("active", active);
          p.hidden = !active;
        });
      });
    });

    $("btn-export-single").addEventListener("click", async () => {
      try {
        await apiDownload("/api/export-single", buildPayload({ target_index: STATE.activeFileIndex }), "부서_양식통일본.hwpx");
      } catch (err) {
        setBanner(err.message, true);
      }
    });

    $("btn-export-merged").addEventListener("click", async () => {
      try {
        await apiDownload("/api/export-merged", buildPayload(), "업무보고_전체합본.hwpx");
      } catch (err) {
        setBanner(err.message, true);
      }
    });

    $("btn-export-zip").addEventListener("click", async () => {
      try {
        await apiDownload("/api/export-zip", buildPayload(), "부서양식_취합_통일패키지.zip");
      } catch (err) {
        setBanner(err.message, true);
      }
    });

    $("btn-export-xlsx").addEventListener("click", async () => {
      try {
        await apiDownload("/api/export-report-xlsx", buildPayload(), "부서별_양식검수_리포트.xlsx");
      } catch (err) {
        setBanner(err.message, true);
      }
    });

    async function handleOpenHancom(mode) {
      setBanner("표준 .hwpx 생성 및 한컴오피스 한글 실행 중...");
      try {
        const res = await apiJson("/api/open-in-hancom", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(buildPayload({ mode, target_index: STATE.activeFileIndex })),
        });
        const box = $("hancom-result-box");
        box.hidden = false;
        box.textContent = res.hancom && res.hancom.opened
          ? `한컴오피스 한글로 열었습니다: ${res.saved_path}`
          : `파일 저장 완료(${res.saved_path}) — 자동 실행 불가: ${(res.hancom && res.hancom.error) || ""}`;
        setBanner(box.textContent);
      } catch (err) {
        setBanner(err.message, true);
      }
    }

    $("btn-open-single-hwp").addEventListener("click", () => handleOpenHancom("single"));
    $("btn-open-merged-hwp").addEventListener("click", () => handleOpenHancom("merged"));
  }

  document.addEventListener("DOMContentLoaded", init);
})();
