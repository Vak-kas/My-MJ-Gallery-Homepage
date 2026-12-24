// 수식: $x^2$ · \(x^2\) → 인라인 수식, 빈 줄에서 "$$ " · "\[ " → 블록 수식, 클릭하면 편집 팝오버(실시간 미리보기 + OCR)
// 붙여넣기: ChatGPT 같은 곳에서 복사한 \[ … \] · $$ … $$ · \( … \) · $ … $ 와 화면에 그려진 수식(KaTeX)도 수식으로 바뀜
import { InputRule } from '@tiptap/core';
import { Fragment, Slice } from '@tiptap/pm/model';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { BlockMath, InlineMath } from '@tiptap/extension-mathematics';
import katex from 'katex';
import { dismissOnOutside, h, placeFloating } from '../dom.js';

const KATEX_OPTIONS = { throwOnError: false };

let closeActive = null;

// 수식 칸에 붙여넣은 글이 \[ … \] · $$ … $$ 로 싸여 있으면 → {blocks: [안쪽 …]} (여러 개면 수식 여러 줄),
// \( … \) · $ … $ 하나로 싸여 있으면 → {inline: 안쪽}. 싸개 밖에 다른 글이 섞여 있으면 null (그대로 둠)
const WRAPPED_BLOCK = /\\\[([\s\S]*?)\\\]|\$\$([\s\S]*?)\$\$/g;
// "a \]\[ b" · "a $$ $$ b" → ['a', 'b'] (블록 수식 여러 개가 한 덩어리로 붙은 것)
export const splitJoined = (latex) => (latex || '').split(/\\\]\s*\\\[|\$\$\s*\$\$/).map((x) => x.trim()).filter(Boolean);
export const parseWrapped = (raw) => {
    const text = (raw || '').trim();
    const blocks = [...text.matchAll(WRAPPED_BLOCK)].map((m) => (m[1] ?? m[2]).trim()).filter(Boolean);
    if (blocks.length && !text.replace(WRAPPED_BLOCK, '').trim()) return { blocks };
    // 바깥 싸개는 이미 벗겨지고 이음매(\]\[)만 남은 것: "a \]\[ b \]\[ c"
    const parts = splitJoined(text.replace(/^\\\[/, '').replace(/\\\]$/, ''));
    if (parts.length > 1) return { blocks: parts };
    const m = text.match(/^\\\(([\s\S]+)\\\)$/) || text.match(/^\$([^$]+)\$$/);
    return m && m[1].trim() ? { inline: m[1].trim() } : null;
};

// pos 위치의 수식 노드를 편집하는 팝오버
export const openMathEditor = (editor, pos, { isNew = false } = {}) => {
    closeActive?.();
    const node = editor.state.doc.nodeAt(pos);
    if (!node || !['inlineMath', 'blockMath'].includes(node.type.name)) return;
    const { api, notify } = editor.storage.inlineMath;

    let type = node.type.name;
    const input = h('textarea', { class: 'mj-math__input', rows: 3, spellcheck: 'false', placeholder: '예: \\frac{a}{b}, x^2 + y^2 = z^2' });
    input.value = node.attrs.latex || '';
    const preview = h('div', { class: 'mj-math__preview' });
    const modeBtn = h('button', { type: 'button', class: 'mj-chip' });
    const ocrInput = h('input', { type: 'file', accept: 'image/*', hidden: true });
    const ocrBtn = h('button', { type: 'button', class: 'mj-chip', text: '📷 수식 이미지 인식' });

    const renderPreview = () => {
        // 싸개(\[ \] 등)째 붙여넣은 것: 하나면 싸개를 벗기고, 여러 개면 수식 여러 줄로 보여 줌
        const wrapped = parseWrapped(input.value);
        if (wrapped?.inline) input.value = wrapped.inline;
        if (wrapped?.blocks) {
            type = 'blockMath';
            if (wrapped.blocks.length === 1) input.value = wrapped.blocks[0];
            else {
                modeBtn.textContent = `블록 수식 ${wrapped.blocks.length}개로 들어가요`;
                preview.classList.remove('is-empty');
                preview.replaceChildren(...wrapped.blocks.map((latex) => {
                    const row = h('div');
                    try { katex.render(latex, row, { ...KATEX_OPTIONS, displayMode: true }); } catch (err) { row.textContent = err.message; }
                    return row;
                }));
                return;
            }
        }
        const latex = input.value.trim();
        modeBtn.textContent = type === 'blockMath' ? '블록 수식 ↔ 인라인' : '인라인 수식 ↔ 블록';
        if (!latex) {
            preview.textContent = '미리보기';
            preview.classList.add('is-empty');
            return;
        }
        preview.classList.remove('is-empty');
        try {
            katex.render(latex, preview, { ...KATEX_OPTIONS, displayMode: type === 'blockMath' });
        } catch (err) {
            preview.textContent = err.message;
        }
    };

    const panel = h('div', { class: 'mj-pop mj-math' }, [
        h('div', { class: 'mj-pop__title', text: '수식 (LaTeX)' }),
        input,
        preview,
        h('div', { class: 'mj-math__row' }, [
            modeBtn,
            ocrBtn,
            ocrInput,
            h('span', { class: 'mj-math__hint', text: type === 'blockMath' ? '⌘/Ctrl+Enter 완료' : 'Enter 완료' }),
            h('button', { type: 'button', class: 'mj-btn mj-btn--primary', text: '완료', onclick: () => finish(true) }),
        ]),
    ]);

    const currentPos = () => {
        // 다른 사용자가 없으니 문서 변경은 이 팝오버의 동작뿐 → 처음 위치 그대로 유효
        const current = editor.state.doc.nodeAt(pos);
        return current && ['inlineMath', 'blockMath'].includes(current.type.name) ? pos : null;
    };

    let cleanup = () => {};
    const finish = (commit) => {
        cleanup();
        panel.remove();
        closeActive = null;
        const at = currentPos();
        if (at === null) return;
        const current = editor.state.doc.nodeAt(at);
        const latex = input.value.trim();
        const chain = editor.chain();
        const many = commit ? parseWrapped(latex)?.blocks : null;
        if (many && many.length > 1) {   // \[ … \] 여러 개 → 블록 수식 여러 개
            chain.insertContentAt({ from: at, to: at + current.nodeSize }, many.map((x) => ({ type: 'blockMath', attrs: { latex: x } }))).focus().run();
            return;
        }
        if (commit && latex) {
            if (type !== current.type.name) {
                // 인라인 → 블록이면 문단이 자동으로 나뉘고, 블록 → 인라인이면 새 문단에 담김
                const replacement = type === 'blockMath'
                    ? { type: 'blockMath', attrs: { latex } }
                    : { type: 'paragraph', content: [{ type: 'inlineMath', attrs: { latex } }] };
                chain.insertContentAt({ from: at, to: at + current.nodeSize }, replacement).focus().run();
                return;
            } else if (latex !== current.attrs.latex) {
                chain.command(({ tr }) => {
                    tr.setNodeMarkup(at, undefined, { ...current.attrs, latex });
                    return true;
                });
            }
            chain.focus(at + 1).run();
            return;
        }
        if (commit && !latex) {
            chain.deleteRange({ from: at, to: at + current.nodeSize }).focus().run();
            return;
        }
        // 취소: 새로 만든 빈 수식이면 지움
        if (isNew && !current.attrs.latex) chain.deleteRange({ from: at, to: at + current.nodeSize });
        chain.focus().run();
    };

    input.addEventListener('input', renderPreview);
    input.addEventListener('keydown', (e) => {
        if (e.isComposing) return;
        const submit = type === 'blockMath' ? (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) : (e.key === 'Enter' && !e.shiftKey);
        if (submit) {
            e.preventDefault();
            finish(true);
        }
    });
    modeBtn.addEventListener('click', () => {
        if ((parseWrapped(input.value)?.blocks || []).length > 1) return;
        type = type === 'blockMath' ? 'inlineMath' : 'blockMath';
        renderPreview();
    });
    ocrBtn.addEventListener('click', () => ocrInput.click());
    ocrInput.addEventListener('change', async () => {
        const file = ocrInput.files?.[0];
        if (!file) return;
        ocrBtn.disabled = true;
        ocrBtn.textContent = '인식 중…';
        try {
            const latex = await api.mathOcr(file);
            if (latex) {
                input.value = latex;
                renderPreview();
            } else notify?.('수식을 찾지 못했습니다.', 'error');
        } catch (err) {
            notify?.(`수식 인식 실패: ${err.message}`, 'error');
        } finally {
            ocrBtn.disabled = false;
            ocrBtn.textContent = '📷 수식 이미지 인식';
            ocrInput.value = '';
        }
    });

    document.body.append(panel);
    const anchor = editor.view.nodeDOM(pos);
    placeFloating(anchor instanceof Element ? anchor : editor.view.dom, panel, 'bottom-start');
    renderPreview();
    setTimeout(() => {
        input.focus();
        input.setSelectionRange(input.value.length, input.value.length);
    }, 0);
    cleanup = dismissOnOutside(panel, () => finish(true));
    closeActive = () => finish(true);
};

export const insertMath = (editor, kind) => {
    const type = kind === 'block' ? 'blockMath' : 'inlineMath';
    const { from } = editor.state.selection;
    editor.chain().focus().insertContent({ type, attrs: { latex: '' } }).run();
    // 삽입된 수식 노드 위치 찾기 (커서 바로 앞)
    let found = null;
    editor.state.doc.nodesBetween(Math.max(0, from - 2), Math.min(editor.state.doc.content.size, editor.state.selection.from + 2), (node, pos) => {
        if (node.type.name === type && !node.attrs.latex) found = pos;
    });
    if (found !== null) openMathEditor(editor, found, { isNew: true });
};

// ── 붙여넣은 글 속의 수식 ──
// 글 안의 \( … \) 와 $ … $ ("$5 and $10" 같은 금액은 빼려고 $ 안쪽 앞뒤에 공백이 없을 때만)
const INLINE_MATH = /\\\((.+?)\\\)|(?<![\\$\w])\$([^\s$](?:[^$\n]*?[^\s$\\])?)\$(?![\w$])/g;
const BLOCK_MARKS = [['\\[', '\\]'], ['$$', '$$']];

// "a \(x\) b" → [{text: 'a '}, {latex: 'x'}, {text: ' b'}]
export const splitInlineMath = (text) => {
    const parts = [];
    let last = 0;
    for (const m of text.matchAll(INLINE_MATH)) {
        const latex = (m[1] ?? m[2]).trim();
        if (!latex) continue;
        if (m.index > last) parts.push({ text: text.slice(last, m.index) });
        parts.push({ latex });
        last = m.index + m[0].length;
    }
    if (last < text.length) parts.push({ text: text.slice(last) });
    return parts;
};

// 문단들(글만) → 블록 수식이 시작되는 문단이면 {latex, used: 쓴 문단 수}. "\[ … \]" 가 한 문단이거나 여러 줄(문단)에 걸쳐 있음
export const blockMathAt = (lines, i) => {
    const first = lines[i];
    if (first == null) return null;
    for (const [open, close] of BLOCK_MARKS) {
        if (!first.startsWith(open)) continue;
        const body = [first.slice(open.length)];
        for (let j = i; j < lines.length && j < i + 80 && lines[j] != null; j++) {
            if (j > i) body.push(lines[j]);
            const cur = body[body.length - 1];
            if (cur.trimEnd().endsWith(close) && (j > i || cur.trim().length >= close.length)) {
                body[body.length - 1] = cur.trimEnd().slice(0, -close.length);
                const latex = body.map((x) => x.trim()).filter(Boolean).join('\n');
                return latex ? { latex, used: j - i + 1 } : null;
            }
        }
    }
    return null;
};

const transformPastedMath = (fragment, schema) => {
    const { inlineMath, blockMath } = schema.nodes;
    let blocks = 0, changed = false;
    const inline = (node) => {
        const out = [];
        node.forEach((child) => {
            if (!child.isText || child.marks.some((m) => m.type.spec.code)) return out.push(child);
            const parts = splitInlineMath(child.text);
            if (!parts.some((p) => p.latex)) return out.push(child);
            changed = true;
            parts.forEach((p) => out.push(p.latex ? inlineMath.create({ latex: p.latex }) : schema.text(p.text, child.marks)));
        });
        return node.copy(Fragment.fromArray(out));
    };
    const walk = (frag) => {
        const kids = [];
        frag.forEach((k) => kids.push(k));
        // 글만 든 문단은 그 글, 아니면 null (수식 묶음이 끊기는 자리)
        const lines = kids.map((k) => (k.type.name === 'paragraph' && !k.type.spec.code ? k.textBetween(0, k.content.size, '\n', '\n').trim() : null));
        const out = [];
        for (let i = 0; i < kids.length; i++) {
            const kid = kids[i];
            const found = blockMathAt(lines, i);
            if (found) {
                splitJoined(found.latex).forEach((latex) => out.push(blockMath.create({ latex })));
                blocks++;
                i += found.used - 1;
            } else if (kid.type.spec.code) out.push(kid);
            else if (kid.isTextblock) out.push(inline(kid));
            else if (kid.content.size) out.push(kid.copy(walk(kid.content)));
            else out.push(kid);
        }
        return Fragment.fromArray(out);
    };
    const result = walk(fragment);
    return { fragment: result, blocks, changed: changed || blocks > 0 };
};

// 화면에 그려진 수식(KaTeX)을 복사해 온 HTML → 우리 수식 노드의 HTML 로 (LaTeX 원문은 annotation 에 들어 있음)
const katexHtmlToMath = (html) => {
    if (!html.includes('katex')) return html;
    const doc = new DOMParser().parseFromString(html, 'text/html');
    let hit = false;
    const swap = (el, block) => {
        const latex = el.querySelector('annotation[encoding="application/x-tex"]')?.textContent?.trim();
        if (!latex) return;
        const node = doc.createElement(block ? 'div' : 'span');
        node.setAttribute('data-type', block ? 'block-math' : 'inline-math');
        node.setAttribute('data-latex', latex);
        el.replaceWith(node);
        hit = true;
    };
    doc.querySelectorAll('.katex-display').forEach((el) => swap(el, true));
    doc.querySelectorAll('.katex').forEach((el) => swap(el, false));
    return hit ? doc.body.innerHTML : html;
};

const mathPastePlugin = () => new Plugin({
    key: new PluginKey('mjMathPaste'),
    props: {
        transformPastedHTML: (html) => katexHtmlToMath(html),
        transformPasted: (slice, view) => {
            if (view.state.selection.$from.parent.type.spec.code) return slice;   // 코드 블록 안에서는 글자 그대로
            const { fragment, blocks, changed } = transformPastedMath(slice.content, view.state.schema);
            if (!changed) return slice;
            return blocks ? new Slice(fragment, 0, 0) : new Slice(fragment, slice.openStart, slice.openEnd);
        },
    },
});

export const createMathExtensions = ({ api, notify }) => {
    let editorRef = null;
    const onClick = (node, pos) => editorRef && openMathEditor(editorRef, pos);

    const Inline = InlineMath.extend({
        addStorage() {
            return { api, notify };
        },
        onCreate() {
            this.parent?.();
            editorRef = this.editor;
        },
        addInputRules() {
            // $x$ (앞뒤 공백 없는 내용) → 인라인 수식. "$5 and $10" 같은 금액은 변환되지 않도록 공백 규칙 적용
            return [
                new InputRule({
                    find: /(^|[^$\\\w])\$([^\s$](?:[^$\n]*[^\s$\\])?)\$$/,
                    handler: ({ state, range, match }) => {
                        const from = range.from + match[1].length;
                        state.tr.replaceWith(from, range.to, this.type.create({ latex: match[2] }));
                    },
                }),
                // \(x\) → 인라인 수식
                new InputRule({
                    find: /\\\(([^\n]+?)\\\)$/,
                    handler: ({ state, range, match }) => {
                        if (match[1].trim()) state.tr.replaceWith(range.from, range.to, this.type.create({ latex: match[1].trim() }));
                    },
                }),
            ];
        },
        addProseMirrorPlugins() {
            return [...(this.parent?.() || []), mathPastePlugin()];
        },
    }).configure({ onClick, katexOptions: KATEX_OPTIONS });

    const Block = BlockMath.extend({
        addInputRules() {
            return [
                new InputRule({
                    find: /^(?:\$\$|\\\[)\s$/,
                    handler: ({ state, range }) => {
                        const $from = state.doc.resolve(range.from);
                        if ($from.parent.type.name !== 'paragraph') return null;
                        const at = $from.before();
                        state.tr.replaceWith(at, $from.after(), this.type.create({ latex: '' }));
                        setTimeout(() => editorRef && openMathEditor(editorRef, at, { isNew: true }), 0);
                    },
                }),
            ];
        },
    }).configure({ onClick, katexOptions: { ...KATEX_OPTIONS, displayMode: true } });

    return [Inline, Block];
};
