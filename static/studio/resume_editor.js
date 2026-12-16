/* 이력서 편집기 (Studio › Resume › 이력서 만들기).
 *
 * 문서(doc)는 서버가 준 JSON 한 벌 — 모양은 studio/resume_build.py 머리말. 화면은 이 JSON 으로 A4 쪽을 직접 짓는다:
 * 블록(제목·표의 행·문단)을 하나씩 쪽에 넣어 보고 넘치면 다음 쪽으로 넘김 → 화면의 쪽 나눔이 곧 인쇄(PDF)의 쪽 나눔.
 * 글은 쪽 위에서 바로 고치고(contenteditable), 고칠 때마다 저절로 저장. 모든 글은 textContent 로만 넣음.
 */
(() => {
    'use strict';
    const boot = JSON.parse(document.getElementById('re-boot').textContent);
    const root = document.getElementById('re-root');
    const U = root.dataset;
    const $ = (s) => document.querySelector(s);
    const pagesEl = $('#re-pages'), listEl = $('#re-sections'), panelEl = $('#re-panel'), statusEl = $('#re-status');
    const FONT = {
        gothic: '"Apple SD Gothic Neo","Malgun Gothic","맑은 고딕","Noto Sans KR",sans-serif',
        batang: '"AppleMyungjo","Batang","바탕","Noto Serif KR",serif',
        arial: 'Arial,"Apple SD Gothic Neo","Malgun Gothic","맑은 고딕",sans-serif',
        times: '"Times New Roman","AppleMyungjo","Batang","바탕",serif',
    };
    let doc = boot.data, sel = { type: 'doc' }, mode = 'edit', zoom = 1;
    const undo = [], redo = [], opened = new Set();
    let lastKey = '', lastAt = 0, saveTimer = null, dirty = false, saving = null, drag = null;

    // ── 작은 도구 ──
    function h(tag, props, ...kids) {
        const [name, ...cls] = tag.split('.');
        const el = document.createElement(name || 'div');
        if (cls.length) el.className = cls.join(' ');
        for (const [k, v] of Object.entries(props || {})) {
            if (v == null || v === false) continue;
            if (k === 'style') Object.assign(el.style, v);
            else if (k === 'data') Object.assign(el.dataset, v);
            else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
            else if (k in el) el[k] = v;
            else el.setAttribute(k, v);
        }
        for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
        return el;
    }
    const uid = () => 'u' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
    const sum = (a) => a.reduce((x, y) => x + y, 0);
    const clamp = (v, lo, hi) => Math.min(hi == null ? v : hi, Math.max(lo == null ? v : lo, v));
    const blank = () => ({ t: '', a: '', v: '', b: 0, s: 0, h: 0, cs: 1, rs: 1 });
    const secOf = (id) => doc.sections.find((s) => s.id === id);
    const esc = (v) => CSS.escape(String(v));
    function toast(text) {
        const el = h('div.re-toast', { textContent: text });
        document.body.append(el);
        setTimeout(() => el.remove(), 3200);
    }

    // ── 바꾸기 · 되돌리기 · 저장 ──
    function change(fn, opt = {}) {
        const now = Date.now();
        if (!(opt.key && opt.key === lastKey && now - lastAt < 900)) {   // 같은 칸을 이어서 바꾸는 것은 되돌리기 한 번으로
            undo.push(JSON.stringify(doc));
            if (undo.length > 100) undo.shift();
        }
        lastKey = opt.key || '';
        lastAt = now;
        redo.length = 0;
        fn();
        scheduleSave();
        if (opt.soft) return;
        renderPages();
        renderList();
        if (opt.panel) renderPanel();
        paintTools();
    }
    function step(from, to) {
        if (!from.length) return;
        to.push(JSON.stringify(doc));
        doc = JSON.parse(from.pop());
        lastKey = '';
        if (sel.sid && !secOf(sel.sid)) sel = { type: 'doc' };
        scheduleSave();
        renderAll();
    }
    function setStatus(text, bad) {
        statusEl.textContent = text;
        statusEl.classList.toggle('is-bad', !!bad);
    }
    function scheduleSave() {
        dirty = true;
        setStatus('저장 중…');
        clearTimeout(saveTimer);
        saveTimer = setTimeout(save, 700);
    }
    async function save() {
        clearTimeout(saveTimer);
        if (saving) await saving;
        if (!dirty) return true;
        dirty = false;
        saving = fetch(U.save, {
            method: 'POST', credentials: 'same-origin', keepalive: true,
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': U.csrf },
            body: JSON.stringify({ name: $('#re-name').value, data: doc }),
        }).then((r) => r.json()).then((j) => {
            if (!j.ok) throw new Error(j.error || '저장 실패');
            if (!dirty) setStatus(`저장됨 · ${j.saved}`);
            return true;
        }).catch((err) => {
            dirty = true;
            setStatus(`저장하지 못했어요 — ${err.message}`, true);
            return false;
        });
        const ok = await saving;
        saving = null;
        return ok;
    }

    // ── 표의 칸 정리 (합친 칸 · 숨긴 행) — 서버의 grid() 와 같은 규칙 ──
    function grid(sec) {
        const rows = [];
        sec.rows.forEach((row, ri) => { if (row.on) rows.push({ row, ri }); });
        const n = sec.cols.length, covered = new Set();
        return rows.map(({ row, ri }, vi) => {
            const cells = [];
            for (let ci = 0; ci < n; ci++) {
                if (covered.has(`${vi}:${ci}`)) continue;
                const cell = row.cells[ci];
                let cs = 1;
                while (cs < cell.cs && ci + cs < n && !covered.has(`${vi}:${ci + cs}`)) cs++;
                const rs = Math.max(1, Math.min(cell.rs, rows.length - vi));
                for (let dr = 0; dr < rs; dr++) for (let dc = 0; dc < cs; dc++) if (dr || dc) covered.add(`${vi + dr}:${ci + dc}`);
                cells.push({ ci, cell, cs, rs });
            }
            return { row, ri, cells, span: Math.max(1, ...cells.map((c) => c.rs)) };
        });
    }
    function groups(g, whole) {   // 세로로 합친 칸이 걸친 행들은 한 묶음 — 쪽 사이에서 갈라지지 않게
        if (whole) return g.length ? [g] : [];
        const out = [];
        for (let i = 0; i < g.length;) {
            let end = i + g[i].span, j = i + 1;
            while (j < end && j < g.length) { end = Math.max(end, j + g[j].span); j++; }
            out.push(g.slice(i, j));
            i = j;
        }
        return out;
    }
    function pairs(sec) {   // 인적 사항 표 → [{l: 이름표 칸, v: 값 칸}] (자유 양식 머리 부분)
        const out = [];
        sec.rows.forEach((row, ri) => {
            if (!row.on) return;
            let label = null;
            row.cells.forEach((cell, ci) => {
                if (cell.h) label = { ri, ci, cell };
                else if (label) { out.push({ l: label, v: { ri, ci, cell } }); label = null; }
            });
        });
        return out;
    }

    // ── 쪽 그리기 ──
    function focusKey() {
        const el = document.activeElement;
        return el && pagesEl.contains(el) && el.dataset.k ? [el.dataset.k, el.dataset.sid || '', el.dataset.r || '', el.dataset.c || ''] : null;
    }
    function findEl([k, sid, r, c]) {
        let q = `[data-k="${esc(k)}"]`;
        if (sid) q += `[data-sid="${esc(sid)}"]`;
        if (r) q += `[data-r="${esc(r)}"]`;
        if (c) q += `[data-c="${esc(c)}"]`;
        return pagesEl.querySelector(q);
    }
    function renderPages() {
        const st = doc.style, edit = mode === 'edit', free = doc.template === 'free';
        const keep = focusKey();
        pagesEl.replaceChildren();
        pagesEl.classList.toggle('is-free', free);
        const vars = {
            '--re-font': FONT[st.font] || FONT.gothic, '--re-size': `${st.size}pt`, '--re-lh': st.lh, '--re-para': `${st.para}pt`, '--re-gap': `${st.gap}mm`,
            '--re-h2': `${st.h2}pt`, '--re-pad': `${st.pad}mm`, '--re-bw': `${st.bw}pt`, '--re-bc': st.bc, '--re-hbg': st.hbg, '--re-hsize': `${st.hsize}pt`,
            '--re-hweight': st.hbold ? 700 : 400, '--re-title': `${st.title_size}pt`,
        };
        for (const [k, v] of Object.entries(vars)) pagesEl.style.setProperty(k, v);
        const contentMm = 210 - st.ml - st.mr;
        let page, body;
        const newPage = () => {
            body = h('div.re-body');
            page = h('div.re-page', { style: { padding: `${st.mt}mm ${st.mr}mm ${st.mb}mm ${st.ml}mm` } }, body);
            pagesEl.append(page);
        };
        const fits = () => body.scrollHeight <= body.clientHeight + 1;
        const over = () => { if (!fits()) page.classList.add('is-over'); };   // 한 덩어리가 한 쪽보다 큼 — 쪽을 늘려서라도 다 보여 줌
        const place = (el, head) => {   // 안 들어가면 다음 쪽으로. head(섹션 제목)가 바로 위에 혼자 남으면 같이 넘김
            body.append(el);
            if (!fits() && body.children.length > 1) {
                el.remove();
                const withHead = head && body.lastChild === head;
                if (withHead) head.remove();
                if (body.firstChild) newPage();
                if (withHead) body.append(head);
                body.append(el);
            }
            over();
        };
        const ed = (tag, k, data, text, props) => {
            const el = h(tag, { ...props, data: { k, ...data }, spellcheck: false, textContent: text });
            if (edit) {
                try { el.contentEditable = 'plaintext-only'; } catch (e) { el.contentEditable = 'true'; }
            }
            return el;
        };
        const photoEl = () => h('img', { src: U.photo, alt: '증명사진' });
        const heading = (sec) => {
            if (sec.brk && body.firstChild) newPage();
            const el = ed('h2.re-h2', 'h2', { sid: sec.id }, sec.title);
            place(el);
            return el;
        };

        const rowEl = (sec, item) => {
            const tr = h('tr', { data: { sid: sec.id, r: item.ri } });
            const minH = item.row.h || st.row_h;
            for (const { ci, cell, cs, rs } of item.cells) {
                const col = sec.cols[ci];
                const td = ed('td' + (cell.h ? '.re-h' : ''), 'td', { sid: sec.id, r: item.ri, c: ci }, cell.t, { colSpan: cs, rowSpan: rs });
                td.style.textAlign = cell.a || col.a || (cell.h ? 'center' : 'left');
                td.style.verticalAlign = cell.v || col.v || 'middle';
                if (cell.b) td.style.fontWeight = '700';
                if (cell.s) td.style.fontSize = `${cell.s}pt`;
                if (minH) td.style.height = `${minH}mm`;
                tr.append(td);
            }
            return tr;
        };
        const table = (sec, head) => {
            const g = grid(sec);
            const photo = sec.kind === 'info' && st.photo && boot.has_photo;
            const tableMm = contentMm * sec.tw / 100, photoMm = photo ? st.photo_w + 2 : 0, total = sum(sec.cols.map((c) => c.w)) || 1;
            const widths = sec.cols.map((c) => (tableMm - photoMm) * c.w / total);
            if (photo) widths.push(photoMm);
            let first = true, t, tb;
            const open = () => {
                t = h('table.re-table', { data: { sid: sec.id }, style: { width: `${sum(widths)}mm` } }, h('colgroup', null, widths.map((w) => h('col', { style: { width: `${w}mm` } }))));
                if (sec.head && (first || st.repeat)) {
                    t.append(h('thead', null, h('tr', null, sec.cols.map((col, ci) => {
                        const th = ed('th.re-h', 'th', { sid: sec.id, c: ci }, col.label);
                        if (edit) th.append(h('span.re-grip', { contentEditable: 'false', title: '끌어서 열 너비 조절', data: { grip: ci } }));
                        return th;
                    }))));
                }
                tb = h('tbody');
                t.append(tb);
                body.append(t);
            };
            open();
            groups(g, photo).forEach((group, gi) => {
                const trs = group.map((item) => rowEl(sec, item));
                if (photo && gi === 0) {
                    const box = h('td.re-photo', { rowSpan: group.length }, photoEl());
                    box.firstChild.style.width = `${st.photo_w - 2}mm`;
                    box.firstChild.style.height = `${(st.photo_w - 2) * 4 / 3}mm`;
                    trs[0].append(box);
                }
                tb.append(...trs);
                if (fits()) return;
                if (tb.children.length > trs.length) {   // 이 묶음만 다음 쪽의 새 표로 (머리글 반복)
                    trs.forEach((tr) => tr.remove());
                    newPage();
                    first = false;
                    open();
                    tb.append(...trs);
                } else if (body.children.length > 1) {   // 표의 첫 묶음부터 안 들어감 — 표(와 제목)를 통째로 다음 쪽으로
                    t.remove();
                    const withHead = head && body.lastChild === head;
                    if (withHead) head.remove();
                    if (body.firstChild) newPage();
                    if (withHead) body.append(head);
                    body.append(t);
                }
                over();
            });
        };
        const freeInfo = (sec) => {
            const prs = pairs(sec);
            const at = (p) => ({ sid: sec.id, r: p.ri, c: p.ci });
            const box = h('div.re-fhead', { data: { sid: sec.id } });
            if (st.photo && boot.has_photo) {
                const img = photoEl();
                img.style.width = `${st.photo_w}mm`;
                img.style.height = `${st.photo_w * 4 / 3}mm`;
                box.append(img);
            }
            const right = h('div.re-fright');
            if (prs.length) right.append(ed('h1.re-fname', 'td', at(prs[0].v), prs[0].v.cell.t));
            const list = h('div.re-fpairs');
            prs.slice(1).forEach((p) => {
                if (!edit && !p.v.cell.t.trim()) return;
                list.append(h('div.re-fpair', null, ed('b', 'td', at(p.l), p.l.cell.t), ed('span', 'td', at(p.v), p.v.cell.t)));
            });
            right.append(list);
            box.append(right);
            if (sec.brk && body.firstChild) newPage();
            place(box);
        };
        const freeItems = (sec, head) => {
            const lead = sec.when ? 1 : 0;
            let first = true;
            sec.rows.forEach((row, ri) => {
                if (!row.on) return;
                const at = (c) => ({ sid: sec.id, r: ri, c });
                const item = h('div.re-item', { data: { sid: sec.id, r: ri } });
                const top = h('div.re-top', null, row.cells[lead] ? ed('b', 'td', at(lead), row.cells[lead].t) : null);
                if (lead && (edit || row.cells[0].t)) top.append(ed('span.re-when', 'td', at(0), row.cells[0].t));
                item.append(top);
                const rest = h('p.re-rest');
                row.cells.forEach((cell, ci) => {
                    if (ci <= lead || (!edit && !cell.t.trim())) return;
                    if (rest.firstChild) rest.append(h('i', { textContent: ' · ' }));
                    rest.append(ed('span', 'td', at(ci), cell.t));
                });
                if (rest.firstChild) item.append(rest);
                if (row.desc.length) item.append(ed('div.re-desc', 'desc', { sid: sec.id, r: ri }, row.desc.map((x) => `· ${x}`).join('\n')));
                place(item, first ? head : null);
                first = false;
            });
        };

        newPage();
        if (st.title_on && !free) place(ed('h1.re-title', 'title', {}, st.title, { style: { textAlign: st.title_align } }));
        for (const sec of doc.sections) {
            if (!sec.on) continue;
            if (sec.kind === 'text') {
                const lines = sec.text.length ? sec.text : (edit ? [''] : []);
                if (!lines.length) continue;
                const head = heading(sec);
                lines.forEach((line, i) => place(ed('p.re-para', 'para', { sid: sec.id, r: i }, line), i ? null : head));
            } else if (!sec.rows.some((r) => r.on)) {
                continue;
            } else if (sec.kind === 'info') {
                if (free) freeInfo(sec);
                else {
                    if (sec.brk && body.firstChild) newPage();
                    table(sec, null);
                }
            } else {
                const head = heading(sec);
                if (free) freeItems(sec, head);
                else table(sec, head);
            }
        }
        if (st.sign && st.sign_text.trim()) {
            place(h('div.re-sign', { data: { k: 'sign' }, textContent: st.sign_text.replaceAll('{날짜}', boot.today).replaceAll('{이름}', doc.name || '') }));
        }
        const all = [...pagesEl.children];
        all.forEach((p, i) => { if (st.page_no) p.append(h('div.re-pno', { textContent: `${i + 1} / ${all.length}`, style: { bottom: `${Math.max(3, st.mb / 2 - 2)}mm` } })); });
        $('#re-count').textContent = `${all.length}쪽`;
        paintSel();
        if (keep) {
            const el = findEl(keep);
            if (el && el.isContentEditable) {
                el.focus({ preventScroll: true });
                const range = document.createRange();
                range.selectNodeContents(el);
                range.collapse(false);
                getSelection().removeAllRanges();
                getSelection().addRange(range);
            }
        }
    }

    // ── 고르기 ──
    function selOf(el) {
        const d = el.dataset;
        if (d.k === 'td') return { type: 'cell', sid: d.sid, r: +d.r, c: +d.c };
        if (d.k === 'th') return { type: 'col', sid: d.sid, c: +d.c };
        if (d.k === 'desc') return { type: 'row', sid: d.sid, r: +d.r };
        if (d.k === 'h2' || d.k === 'para') return { type: 'section', sid: d.sid };
        return { type: 'doc' };
    }
    function paintSel() {
        pagesEl.querySelectorAll('.is-sel').forEach((x) => x.classList.remove('is-sel'));
        if (!sel.sid) return;
        pagesEl.querySelectorAll(`[data-sid="${esc(sel.sid)}"]`).forEach((el) => {
            const d = el.dataset;
            const hit = sel.type === 'section' ? (d.k === 'h2' || el.matches('table, .re-fhead'))
                : sel.type === 'row' ? (d.r === String(sel.r) && (d.k === 'td' || d.k === 'desc'))
                : sel.type === 'col' ? (d.c === String(sel.c) && (d.k === 'td' || d.k === 'th'))
                : (d.k === 'td' && d.r === String(sel.r) && d.c === String(sel.c));
            if (hit) el.classList.add('is-sel');
        });
    }
    function select(next, force) {
        const same = JSON.stringify(next) === JSON.stringify(sel);
        sel = next;
        paintSel();
        if (!same || force) renderPanel();
    }

    // ── 문서 고치는 일들 ──
    const padBase = (sec) => sec.rows.forEach((r) => { while (r.base.length < sec.cols.length) r.base.push(null); });
    function addRow(sec, at) {
        sec.rows.splice(at, 0, { id: uid(), src: '', on: true, h: 0, cells: sec.cols.map(() => blank()), base: [], desc: [], base_desc: [] });
    }
    function addCol(sec, at) {
        padBase(sec);
        const w = Math.round(sum(sec.cols.map((c) => c.w)) / Math.max(1, sec.cols.length));
        sec.cols.splice(at, 0, { label: '새 열', base: '', k: null, w: w || 20, a: 'center', v: '' });
        sec.rows.forEach((r) => { r.cells.splice(at, 0, blank()); r.base.splice(at, 0, null); });
    }
    function delCol(sec, at) {
        padBase(sec);
        sec.cols.splice(at, 1);
        sec.rows.forEach((r) => { r.cells.splice(at, 1); r.base.splice(at, 1); });
    }
    function restoreRow(sec, row) {
        row.cells.forEach((cell, j) => { if (row.base[j] != null) cell.t = row.base[j]; });
        row.desc = [...row.base_desc];
    }
    const rowChanged = (row) => row.cells.some((cell, j) => row.base[j] != null && cell.t !== row.base[j]) || row.desc.join('\n') !== row.base_desc.join('\n');
    function move(arr, from, to) {
        if (to < 0 || to >= arr.length || from === to) return;
        arr.splice(to, 0, arr.splice(from, 1)[0]);
    }
    function newSection(kind) {
        const sec = { id: uid(), kind, src: '', title: kind === 'text' ? '새 글' : '새 섹션', base_title: '', on: true, brk: false, head: kind === 'table', when: false, tw: 100, cols: [], rows: [], text: [], base_text: [] };
        if (kind === 'table') {
            sec.cols = ['항목', '내용', '비고'].map((label, i) => ({ label, base: '', k: null, w: i === 1 ? 50 : 25, a: i === 1 ? 'left' : 'center', v: '' }));
            addRow(sec, 0);
        }
        change(() => doc.sections.push(sec));
        select({ type: 'section', sid: sec.id }, true);
        const el = pagesEl.querySelector(`[data-k="h2"][data-sid="${esc(sec.id)}"]`);
        if (el) el.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }

    // ── 왼쪽: 섹션 목록 (포함 여부 · 순서) ──
    function rowLabel(sec, row) {
        const lead = sec.when && row.cells[1] ? row.cells[1].t : '';
        return (lead || (row.cells.find((c) => c.t.trim()) || {}).t || '(빈 행)').replace(/\s+/g, ' ').slice(0, 60);
    }
    function dnd(li, kind, sid, i) {
        li.draggable = true;
        li.addEventListener('dragstart', (e) => { drag = { kind, sid, i }; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', ''); e.stopPropagation(); });
        li.addEventListener('dragend', () => { drag = null; listEl.querySelectorAll('.is-drop').forEach((x) => x.classList.remove('is-drop')); });
        li.addEventListener('dragover', (e) => {
            if (!drag || drag.kind !== kind || drag.sid !== sid) return;
            e.preventDefault();
            e.stopPropagation();
            li.classList.add('is-drop');
        });
        li.addEventListener('dragleave', () => li.classList.remove('is-drop'));
        li.addEventListener('drop', (e) => {
            if (!drag || drag.kind !== kind || drag.sid !== sid) return;
            e.preventDefault();
            e.stopPropagation();
            const from = drag.i;
            drag = null;
            change(() => move(kind === 'sec' ? doc.sections : secOf(sid).rows, from, i), { panel: true });
        });
    }
    function renderList() {
        listEl.replaceChildren(...doc.sections.map((sec, si) => {
            const shown = sec.rows.filter((r) => r.on).length;
            const open = opened.has(sec.id) && sec.kind !== 'text';
            const li = h('li.re-sec' + (sel.sid === sec.id ? '.is-on' : ''), null,
                h('div.re-sec-row', null,
                    h('span.re-drag', { textContent: '⋮⋮', title: '끌어서 순서 바꾸기' }),
                    h('input', { type: 'checkbox', checked: sec.on, title: '이력서에 넣기', onchange: (e) => change(() => { sec.on = e.target.checked; }, { panel: true }) }),
                    h('button.re-sec-name', { type: 'button', textContent: sec.title || '(제목 없음)', onclick: () => {
                        select({ type: 'section', sid: sec.id }, true);
                        renderList();
                        const el = pagesEl.querySelector(`[data-sid="${esc(sec.id)}"]`);
                        if (el) el.scrollIntoView({ block: 'center', behavior: 'smooth' });
                    } }),
                    sec.kind === 'text' ? h('span.re-n', { textContent: '글' })
                        : h('button.re-n', { type: 'button', textContent: `${shown} / ${sec.rows.length} ${open ? '▴' : '▾'}`, title: '항목 펼치기', onclick: () => { if (open) opened.delete(sec.id); else opened.add(sec.id); renderList(); } })));
            dnd(li, 'sec', '', si);
            if (open) {
                li.append(h('ul.re-rows', null, sec.rows.map((row, ri) => {
                    const item = h('li', null,
                        h('span.re-drag', { textContent: '⋮⋮' }),
                        h('input', { type: 'checkbox', checked: row.on, onchange: (e) => change(() => { row.on = e.target.checked; }, { panel: true }) }),
                        h('span.re-row-name', { textContent: rowLabel(sec, row), title: rowLabel(sec, row) }),
                        rowChanged(row) ? h('span.re-dot', { title: '원본과 다르게 고친 항목', textContent: '●' }) : null);
                    dnd(item, 'row', sec.id, ri);
                    return item;
                })));
            }
            return li;
        }));
    }

    // ── 오른쪽: 고른 것에 맞는 설정 ──
    const F = (label, ...kids) => h('label.re-f', null, h('span', { textContent: label }), ...kids);
    const G = (title, ...kids) => h('section.re-g', null, h('h3', { textContent: title }), ...kids);
    const num = (key, get, set, o = {}) => h('input', {
        type: 'number', value: get(), min: o.min, max: o.max, step: o.step || 1,
        oninput: (e) => { const v = parseFloat(e.target.value); if (!isNaN(v)) change(() => set(clamp(v, o.min, o.max)), { key }); },
    });
    const txt = (key, get, set, o = {}) => h(o.area ? 'textarea' : 'input', { value: get(), rows: o.area ? 4 : null, oninput: (e) => change(() => set(e.target.value), { key }) });
    const color = (key, get, set) => h('input', { type: 'color', value: get(), oninput: (e) => change(() => set(e.target.value), { key }) });
    const chk = (label, get, set) => h('label.re-c', null, h('input', { type: 'checkbox', checked: get(), onchange: (e) => change(() => set(e.target.checked), { panel: true }) }), label);
    const btn = (label, fn, cls) => h('button.re-b' + (cls ? '.' + cls : ''), { type: 'button', textContent: label, onclick: fn });
    const seg = (options, get, set) => h('div.re-seg', null, options.map(([value, label]) =>
        h('button' + (get() === value ? '.is-on' : ''), { type: 'button', textContent: label, onclick: () => change(() => set(value), { panel: true }) })));
    const pick = (options, get, set) => {
        const el = h('select', { onchange: (e) => change(() => set(e.target.value), { panel: true }) }, options.map(([value, label]) => h('option', { value, textContent: label })));
        el.value = get();
        return el;
    };
    const HA = [['', '기본'], ['left', '왼쪽'], ['center', '가운데'], ['right', '오른쪽']];
    const VA = [['', '기본'], ['top', '위'], ['middle', '가운데'], ['bottom', '아래']];
    const crumbs = (sec) => h('div.re-crumbs', null,
        btn('문서', () => select({ type: 'doc' })),
        btn(sec.kind === 'text' ? '글' : '표', () => select({ type: 'section', sid: sec.id })),
        sel.r != null ? btn('행', () => select({ type: 'row', sid: sec.id, r: sel.r })) : null,
        sel.c != null ? btn('열', () => select({ type: 'col', sid: sec.id, c: sel.c })) : null,
        sel.type === 'cell' ? h('b', { textContent: '칸' }) : null);

    function docPanel() {
        const st = doc.style, free = doc.template === 'free';
        const s = (k) => [() => st[k], (v) => { st[k] = v; }];
        return [
            h('h2', { textContent: '문서 설정' }),
            h('p.re-hint', { textContent: '쪽 위의 글·표를 누르면 그것의 설정이 여기에 나와요.' }),
            G('용지 · 글자',
                h('p.re-hint', { textContent: 'A4 (210 × 297mm) · 여백 mm' }),
                h('div.re-4', null, F('위', num('mt', ...s('mt'), { min: 5, max: 40 })), F('아래', num('mb', ...s('mb'), { min: 5, max: 40 })), F('왼쪽', num('ml', ...s('ml'), { min: 5, max: 40 })), F('오른쪽', num('mr', ...s('mr'), { min: 5, max: 40 }))),
                F('글꼴', pick([['gothic', '고딕 (맑은 고딕)'], ['batang', '명조 (바탕)'], ['arial', 'Arial + 고딕'], ['times', 'Times New Roman + 바탕']], ...s('font'))),
                h('div.re-2', null, F('글자 크기 pt', num('size', ...s('size'), { min: 6, max: 16, step: 0.5 })), F('줄 간격', num('lh', ...s('lh'), { min: 1, max: 2.5, step: 0.05 }))),
                h('div.re-2', null, F('문단 뒤 간격 pt', num('para', ...s('para'), { min: 0, max: 20 })), F('섹션 간격 mm', num('gap', ...s('gap'), { min: 0, max: 30 }))),
                F('섹션 제목 크기 pt', num('h2', ...s('h2'), { min: 7, max: 24, step: 0.5 }))),
            free ? null : G('문서 제목',
                chk('제목 넣기', ...s('title_on')),
                F('제목', txt('title', ...s('title'))),
                h('div.re-2', null, F('크기 pt', num('title_size', ...s('title_size'), { min: 8, max: 40 })), F('정렬', seg([['left', '왼쪽'], ['center', '가운데'], ['right', '오른쪽']], ...s('title_align'))))),
            G('표 (모든 표에)',
                h('div.re-2', null, F('칸 안쪽 여백 mm', num('pad', ...s('pad'), { min: 0, max: 8, step: 0.1 })), F('행 최소 높이 mm', num('row_h', ...s('row_h'), { min: 0, max: 60 }))),
                h('div.re-2', null, F('테두리 굵기 pt', num('bw', ...s('bw'), { min: 0, max: 4, step: 0.25 })), F('테두리 색', color('bc', ...s('bc')))),
                h('div.re-2', null, F('머리글 배경', color('hbg', ...s('hbg'))), F('머리글 크기 pt', num('hsize', ...s('hsize'), { min: 6, max: 16, step: 0.5 }))),
                chk('머리글 굵게', ...s('hbold')),
                chk('표가 다음 쪽으로 넘어가면 머리글 반복', ...s('repeat'))),
            G('사진 · 쪽 번호 · 확인 문구',
                boot.has_photo ? chk('증명사진 넣기', ...s('photo')) : h('p.re-hint', { textContent: '증명사진은 왼쪽 아래 "원본 인적 사항" 에서 올려요.' }),
                boot.has_photo ? F('사진 너비 mm (3:4)', num('photo_w', ...s('photo_w'), { min: 15, max: 60 })) : null,
                chk('쪽 번호 넣기', ...s('page_no')),
                chk('맨 아래 확인 문구 넣기', ...s('sign')),
                F('확인 문구 ({날짜} · {이름} 은 저절로 채워짐)', txt('sign_text', ...s('sign_text'), { area: true })),
                F('서명에 쓸 이름', txt('name', () => doc.name, (v) => { doc.name = v; }))),
        ];
    }
    function sectionPanel(sec) {
        const si = doc.sections.indexOf(sec);
        const p = (k) => [() => sec[k], (v) => { sec[k] = v; }];
        const out = [
            crumbs(sec), h('h2', { textContent: sec.kind === 'text' ? '글 섹션' : sec.kind === 'info' ? '인적 사항 표' : '표 섹션' }),
            G('섹션',
                F('제목', txt('sec-title' + sec.id, ...p('title'))),
                chk('이력서에 넣기', ...p('on')),
                chk('이 섹션부터 새 쪽에서 시작', ...p('brk')),
                h('div.re-btns', null, btn('▲ 위로', () => change(() => move(doc.sections, si, si - 1), { panel: true })), btn('▼ 아래로', () => change(() => move(doc.sections, si, si + 1), { panel: true })))),
        ];
        if (sec.kind !== 'text') {
            out.push(G('표',
                chk('머리글 행 보이기', ...p('head')),
                F('표 너비 %', num('tw' + sec.id, ...p('tw'), { min: 30, max: 100, step: 5 })),
                doc.template === 'free' && sec.kind === 'table' ? chk('첫 열은 기간 (자유 양식에서 오른쪽에 작게)', ...p('when')) : null,
                h('div.re-btns', null, btn('+ 행 추가', () => change(() => addRow(sec, sec.rows.length), { panel: true })), btn('+ 열 추가', () => change(() => addCol(sec, sec.cols.length), { panel: true }))),
                btn('합친 칸 모두 나누기', () => change(() => sec.rows.forEach((r) => r.cells.forEach((c) => { c.cs = 1; c.rs = 1; }))))));
        }
        out.push(G('원본 · 삭제',
            sec.src ? btn('↺ 이 섹션을 원본 내용으로 되돌리기', () => {
                if (!confirm('이 섹션에서 고친 글을 원본(Studio 에서 마지막으로 불러온 내용)으로 되돌릴까요?')) return;
                change(() => {
                    sec.title = sec.base_title;
                    sec.cols.forEach((c) => { if (c.k != null) c.label = c.base; });
                    sec.rows.forEach((r) => restoreRow(sec, r));
                    if (sec.kind === 'text') sec.text = [...sec.base_text];
                }, { panel: true });
            }) : btn('섹션 삭제', () => {
                if (!confirm(`"${sec.title}" 섹션을 지울까요?`)) return;
                change(() => doc.sections.splice(si, 1));
                select({ type: 'doc' }, true);
            }, 'danger'),
            sec.src ? h('p.re-hint', { textContent: 'Studio 에서 온 섹션은 지우는 대신 "이력서에 넣기" 를 끄면 돼요.' }) : null));
        return out;
    }
    function rowTools(sec, r) {
        const row = sec.rows[r];
        return G('행',
            F('행 최소 높이 mm (0 = 기본)', num('rh' + row.id, () => row.h, (v) => { row.h = v; }, { min: 0, max: 80 })),
            h('div.re-btns', null,
                btn('↑ 위에 행', () => { change(() => addRow(sec, r)); select({ ...sel, r: r + 1 }, true); }),
                btn('↓ 아래에 행', () => change(() => addRow(sec, r + 1), { panel: true })),
                btn('▲ 위로', () => { if (r > 0) { change(() => move(sec.rows, r, r - 1)); select({ ...sel, r: r - 1 }, true); } }),
                btn('▼ 아래로', () => { if (r < sec.rows.length - 1) { change(() => move(sec.rows, r, r + 1)); select({ ...sel, r: r + 1 }, true); } })),
            h('div.re-btns', null,
                row.src ? btn('이 행 빼기 (숨기기)', () => { change(() => { row.on = false; }); select({ type: 'section', sid: sec.id }, true); })
                    : btn('행 삭제', () => { change(() => sec.rows.splice(r, 1)); select({ type: 'section', sid: sec.id }, true); }, 'danger'),
                row.src && rowChanged(row) ? btn('↺ 원본으로', () => change(() => restoreRow(sec, row), { panel: true })) : null));
    }
    function colTools(sec, c) {
        const col = sec.cols[c];
        const total = sum(sec.cols.map((x) => x.w)) || 1;
        return G('열',
            sec.head ? F('머리글', txt('cl' + sec.id + c, () => col.label, (v) => { col.label = v; })) : null,
            F('열 너비 % (머리글 경계를 끌어도 돼요)', num('cw' + sec.id + c, () => Math.round(col.w / total * 1000) / 10, (v) => {
                const others = total - col.w;   // 다른 열들의 비율은 그대로 두고 이 열만
                col.w = others > 0 ? Math.max(1, v * others / Math.max(1, 100 - v)) : col.w;
            }, { min: 3, max: 90, step: 0.5 })),
            F('이 열의 가로 정렬', seg(HA.slice(1), () => col.a, (v) => { col.a = v; sec.rows.forEach((r) => { if (!r.cells[c].h) r.cells[c].a = ''; }); })),
            F('이 열의 세로 정렬', seg(VA.slice(1), () => col.v || 'middle', (v) => { col.v = v; sec.rows.forEach((r) => { r.cells[c].v = ''; }); })),
            h('div.re-btns', null,
                btn('← 왼쪽에 열', () => { change(() => addCol(sec, c)); select({ ...sel, c: c + 1 }, true); }),
                btn('→ 오른쪽에 열', () => change(() => addCol(sec, c + 1), { panel: true })),
                sec.cols.length > 1 ? btn('열 삭제', () => {
                    if (!confirm('이 열을 지울까요? 열에 적힌 글도 같이 사라져요.')) return;
                    change(() => delCol(sec, c));
                    select({ type: 'section', sid: sec.id }, true);
                }, 'danger') : null));
    }
    function renderPanel() {
        const sec = sel.sid ? secOf(sel.sid) : null;
        let kids;
        if (!sec || sel.type === 'doc' || (sel.r != null && !sec.rows[sel.r]) || (sel.c != null && !sec.cols[sel.c])) {
            sel = { type: 'doc' };
            kids = docPanel();
        } else if (sel.type === 'section') {
            kids = sectionPanel(sec);
        } else if (sel.type === 'row') {
            const row = sec.rows[sel.r];
            const all = (k) => [() => (row.cells.every((c) => c[k] === row.cells[0][k]) ? row.cells[0][k] : null), (v) => row.cells.forEach((c) => { c[k] = v; })];
            kids = [crumbs(sec), h('h2', { textContent: '행' }),
                G('이 행의 모든 칸', F('가로 정렬', seg(HA, ...all('a'))), F('세로 정렬', seg(VA, ...all('v'))), chk('굵게', () => row.cells.every((c) => c.b), (v) => row.cells.forEach((c) => { c.b = v ? 1 : 0; }))),
                rowTools(sec, sel.r)];
        } else if (sel.type === 'col') {
            kids = [crumbs(sec), h('h2', { textContent: '열' }), colTools(sec, sel.c)];
        } else {
            const cell = sec.rows[sel.r].cells[sel.c];
            const p = (k) => [() => cell[k], (v) => { cell[k] = v; }];
            kids = [crumbs(sec), h('h2', { textContent: '칸' }),
                G('글자 · 정렬',
                    F('가로 정렬', seg(HA, ...p('a'))), F('세로 정렬', seg(VA, ...p('v'))),
                    h('div.re-2', null, F('글자 크기 pt (0 = 기본)', num('cs' + sel.sid + sel.r + sel.c, ...p('s'), { min: 0, max: 30, step: 0.5 })), h('div', null, chk('굵게', () => !!cell.b, (v) => { cell.b = v ? 1 : 0; }), chk('머리글처럼 (배경색)', () => !!cell.h, (v) => { cell.h = v ? 1 : 0; })))),
                doc.template === 'free' ? null : G('칸 합치기',
                    h('div.re-btns', null,
                        btn('→ 오른쪽 칸과 합치기', () => change(() => { cell.cs = Math.min(sec.cols.length - sel.c, cell.cs + 1); })),
                        btn('↓ 아래 칸과 합치기', () => change(() => { cell.rs = Math.min(sec.rows.length, cell.rs + 1); })),
                        cell.cs > 1 || cell.rs > 1 ? btn('나누기', () => change(() => { cell.cs = 1; cell.rs = 1; }, { panel: true })) : null),
                    h('p.re-hint', { textContent: '합치면 이 칸의 글만 남고, 덮인 칸의 글은 나눌 때 다시 보여요.' })),
                rowTools(sec, sel.r), colTools(sec, sel.c)];
        }
        panelEl.replaceChildren(...kids.filter(Boolean));
    }

    // ── 쪽 위에서 일어나는 일 ──
    function bind(el) {
        const d = el.dataset, sec = d.sid ? secOf(d.sid) : null;
        if (d.k === 'title') return { get: () => doc.style.title, set: (v) => { doc.style.title = v; } };
        if (!sec) return null;
        if (d.k === 'h2') return { get: () => sec.title, set: (v) => { sec.title = v; } };
        if (d.k === 'th') return sec.cols[d.c] && { get: () => sec.cols[d.c].label, set: (v) => { sec.cols[d.c].label = v; } };
        if (d.k === 'td') return sec.rows[d.r] && sec.rows[d.r].cells[d.c] && { get: () => sec.rows[d.r].cells[d.c].t, set: (v) => { sec.rows[d.r].cells[d.c].t = v; } };
        if (d.k === 'para') return { get: () => sec.text[d.r] || '', set: (v) => { sec.text.splice(+d.r, 1, ...v.split('\n').map((x) => x.trim()).filter(Boolean)); }, relayout: true };
        if (d.k === 'desc') return sec.rows[d.r] && { get: () => sec.rows[d.r].desc.map((x) => `· ${x}`).join('\n'), set: (v) => { sec.rows[d.r].desc = v.split('\n').map((x) => x.replace(/^[·•\-*]\s*/, '').trim()).filter(Boolean); }, relayout: true };
        return null;
    }
    const blockOf = (el) => el.closest('tr, .re-item, .re-fhead') || el;
    pagesEl.addEventListener('focusin', (e) => {
        const el = e.target.closest('[data-k]');
        if (!el) return;
        el.dataset.h0 = blockOf(el).offsetHeight;
        select(selOf(el));
        renderList();
    });
    pagesEl.addEventListener('focusout', (e) => {
        const el = e.target.closest('[data-k]');
        const b = el && bind(el);
        if (!b) return;
        const text = el.innerText.replace(/\r/g, '').replace(/ /g, ' ').replace(/\n+$/, '');
        if (b.get() === text) return;
        change(() => b.set(text), { soft: true });
        const grew = String(blockOf(el).offsetHeight) !== el.dataset.h0;
        requestAnimationFrame(() => {   // 높이가 바뀌었으면 쪽 나눔을 다시 (글만 바뀌었으면 그대로 둬서 누른 자리의 커서를 지킴)
            const overflow = [...pagesEl.querySelectorAll('.re-page:not(.is-over) .re-body')].some((x) => x.scrollHeight > x.clientHeight + 1);
            if (b.relayout || grew || overflow || el.dataset.k === 'th') renderPages();
            renderList();
            paintTools();
        });
    });
    pagesEl.addEventListener('mousedown', (e) => {
        const grip = e.target.closest('.re-grip');
        if (grip) return startResize(e, grip);
        if (e.target.closest('[data-k]') && mode === 'edit' && !e.target.closest('.re-sign')) return;
        const el = e.target.closest('[data-k]'), tableEl = e.target.closest('.re-table');
        if (el && el.dataset.k !== 'sign') select(selOf(el));
        else if (tableEl && !el) select({ type: 'section', sid: tableEl.dataset.sid });
        else select({ type: 'doc' });
        renderList();
    });
    pagesEl.addEventListener('keydown', (e) => {   // 한 줄짜리 제목에서는 Enter 로 빠져나옴
        if (e.key === 'Enter' && !e.isComposing && ['h2', 'title', 'th'].includes(e.target.dataset.k)) { e.preventDefault(); e.target.blur(); }
        if (e.key === 'Escape') e.target.blur();
    });
    pagesEl.addEventListener('paste', (e) => {   // 붙여넣기는 글자만
        const el = e.target.closest('[contenteditable]');
        if (!el || el.contentEditable === 'plaintext-only') return;
        e.preventDefault();
        document.execCommand('insertText', false, (e.clipboardData || window.clipboardData).getData('text/plain'));
    });
    function startResize(e, grip) {   // 머리글 경계를 끌어 열 너비 조절 — 옆 열과 주고받음
        e.preventDefault();
        const th = grip.parentElement, sec = secOf(th.dataset.sid), c = +grip.dataset.grip, next = sec.cols[c + 1];
        const tableEl = th.closest('table'), colEls = tableEl.querySelectorAll('col');
        const total = sum(sec.cols.map((x) => x.w)), pxPerW = sec.cols.reduce((x, _, i) => x + colEls[i].getBoundingClientRect().width, 0) / zoom / total;
        const w0 = sec.cols[c].w, n0 = next ? next.w : 0, x0 = e.clientX;
        let w = w0, n = n0;
        const mmPerW = parseFloat(colEls[c].style.width) / w0;
        const onMove = (ev) => {
            let dw = (ev.clientX - x0) / zoom / pxPerW;
            dw = Math.max(-(w0 - total * 0.04), next ? Math.min(dw, n0 - total * 0.04) : dw);
            w = w0 + dw;
            n = n0 - dw;
            colEls[c].style.width = `${w * mmPerW}mm`;
            if (next) colEls[c + 1].style.width = `${n * mmPerW}mm`;
        };
        const onUp = () => {
            document.removeEventListener('mousemove', onMove);
            document.removeEventListener('mouseup', onUp);
            document.body.classList.remove('re-resizing');
            if (Math.abs(w - w0) < 0.01) return;
            change(() => { sec.cols[c].w = Math.round(w * 100) / 100; if (next) next.w = Math.round(n * 100) / 100; });
            select({ type: 'col', sid: sec.id, c }, true);
        };
        document.body.classList.add('re-resizing');
        document.addEventListener('mousemove', onMove);
        document.addEventListener('mouseup', onUp);
    }

    // ── 위쪽 도구 · 왼쪽 단추 ──
    function paintTools() {
        $('#re-undo').disabled = !undo.length;
        $('#re-redo').disabled = !redo.length;
        $('#re-zoom').textContent = `${Math.round(zoom * 100)}%`;
        $('#re-mode').textContent = mode === 'edit' ? '👁 미리보기' : '✏️ 편집으로';
        root.classList.toggle('is-preview', mode !== 'edit');
        document.querySelectorAll('[data-template]').forEach((b) => b.classList.toggle('is-on', b.dataset.template === doc.template));
        $('#re-file').value = doc.file;
    }
    function setZoom(z) {
        zoom = clamp(Math.round(z * 10) / 10, 0.5, 2);
        pagesEl.style.zoom = zoom;
        paintTools();
    }
    function renderAll() {
        renderPages();
        renderList();
        renderPanel();
        paintTools();
    }
    $('#re-undo').addEventListener('click', () => step(undo, redo));
    $('#re-redo').addEventListener('click', () => step(redo, undo));
    $('#re-zoom-out').addEventListener('click', () => setZoom(zoom - 0.1));
    $('#re-zoom-in').addEventListener('click', () => setZoom(zoom + 0.1));
    $('#re-zoom').addEventListener('click', () => setZoom(1));
    $('#re-mode').addEventListener('click', () => { mode = mode === 'edit' ? 'preview' : 'edit'; renderAll(); });
    $('#re-panel-toggle').addEventListener('click', () => root.classList.toggle('no-panel'));
    document.querySelectorAll('[data-template]').forEach((b) => b.addEventListener('click', () => change(() => { doc.template = b.dataset.template; }, { panel: true })));
    document.querySelectorAll('[data-add]').forEach((b) => b.addEventListener('click', () => newSection(b.dataset.add)));
    $('#re-name').addEventListener('input', scheduleSave);
    $('#re-file').addEventListener('input', (e) => change(() => { doc.file = e.target.value; }, { key: 'file', soft: true }));
    $('#re-print').addEventListener('click', async () => {
        if (document.activeElement) document.activeElement.blur();
        await save();
        const title = document.title;
        document.title = doc.file || $('#re-name').value || title;   // 브라우저가 PDF 파일 이름으로 씀
        window.addEventListener('afterprint', () => { document.title = title; }, { once: true });
        window.print();
    });
    $('#re-word').addEventListener('click', async () => {
        if (document.activeElement) document.activeElement.blur();
        if (await save()) location.href = U.word;
    });
    $('#re-sync').addEventListener('click', async () => {
        if (document.activeElement) document.activeElement.blur();
        await save();
        setStatus('불러오는 중…');
        try {
            const j = await fetch(U.sync, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': U.csrf }, body: JSON.stringify({ data: doc }) }).then((r) => r.json());
            if (!j.ok) throw new Error(j.error || '실패');
            undo.push(JSON.stringify(doc));
            redo.length = 0;
            doc = j.data;
            setStatus(`저장됨 · ${j.saved}`);
            renderAll();
            toast(j.updated || j.added ? `Studio 에서 바뀐 칸 ${j.updated}개를 반영했고, 새 항목 ${j.added}개를 목록에 더했어요 (새 항목은 체크하면 들어가요).` : 'Studio 와 달라진 것이 없어요.');
        } catch (err) {
            setStatus(`불러오지 못했어요 — ${err.message}`, true);
        }
    });
    $('#re-doc-pick').addEventListener('change', async (e) => { await save(); location.href = e.target.value; });
    document.querySelectorAll('form[data-flush]').forEach((form) => form.addEventListener('submit', async (e) => {
        e.preventDefault();
        if (form.dataset.confirm && !confirm(form.dataset.confirm)) return;
        if (form.dataset.ask) {
            const name = prompt(form.dataset.ask, form.dataset.default || '');
            if (name == null) return;
            form.querySelector('[name=name]').value = name;
        }
        await save();
        form.submit();
    }));
    document.addEventListener('keydown', (e) => {
        if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== 'z') return;
        const el = document.activeElement;
        if (el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))) return;   // 글 쓰는 중에는 브라우저의 되돌리기
        e.preventDefault();
        if (e.shiftKey) step(redo, undo); else step(undo, redo);
    });
    window.addEventListener('pagehide', () => { if (dirty) save(); });
    window.addEventListener('beforeunload', (e) => { if (dirty) { save(); e.preventDefault(); } });

    window.__resume = { get doc() { return doc; }, get sel() { return sel; }, select, change, save, renderAll };
    setStatus(`저장됨 · ${boot.saved}`);
    renderAll();
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(renderPages);   // 글꼴이 늦게 오면 높이가 달라짐
})();
