// 본문 동영상 블록: 올리는 동안 진행률 표시, 캡션. 파일은 다시 인코딩하지 않고 그대로 올라감
import { Node, mergeAttributes } from '@tiptap/core';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { h } from '../dom.js';

export const VIDEO_MAX_BYTES = 95 * 1024 * 1024;
const VIDEO_EXT_RE = /\.(mp4|m4v|mov|webm)$/i;

// uploadId → 업로드 완료 URL (undo/redo 로 옛 blob 주소가 되살아나도 저장 시 교체)
const uploadedUrls = new Map();
const pendingUploads = new Map();
const progress = new Map();           // uploadId → 0~100
const progressViews = new Map();      // uploadId → 화면 갱신 함수

export const isVideoFile = (f) => !!f && ((f.type || '').startsWith('video/') || VIDEO_EXT_RE.test(f.name || ''));

const findByUploadId = (doc, uploadId) => {
    let found = null;
    doc.descendants((node, pos) => {
        if (found) return false;
        if (node.type.name === 'video' && node.attrs.uploadId === uploadId) found = { node, pos };
        return !found;
    });
    return found;
};

export const insertVideoFiles = (editor, files, pos = null) => {
    const { api, notify } = editor.storage.video;
    const videos = Array.from(files || []).filter(isVideoFile).filter((file) => {
        if (file.size <= VIDEO_MAX_BYTES) return true;
        notify?.(`동영상은 95MB 이하만 올릴 수 있어요 (${file.name || '파일'}: ${Math.round(file.size / 1048576)}MB)`, 'error');
        return false;
    });
    if (!videos.length) return false;

    const nodes = videos.map((file) => {
        const uploadId = `v${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
        const blobUrl = URL.createObjectURL(file);
        progress.set(uploadId, 0);
        const job = api.uploadVideo(file, (pct) => {
            progress.set(uploadId, pct);
            progressViews.get(uploadId)?.();
        })
            .then((url) => {
                uploadedUrls.set(uploadId, url);
                const hit = findByUploadId(editor.state.doc, uploadId);
                if (hit) {
                    const tr = editor.state.tr.setNodeMarkup(hit.pos, undefined, { ...hit.node.attrs, src: url, uploadId: null });
                    editor.view.dispatch(tr.setMeta('addToHistory', false));
                }
            })
            .catch((err) => {
                const hit = findByUploadId(editor.state.doc, uploadId);
                if (hit) {
                    const tr = editor.state.tr.delete(hit.pos, hit.pos + hit.node.nodeSize);
                    editor.view.dispatch(tr.setMeta('addToHistory', false));
                }
                notify?.(`동영상 업로드 실패: ${err.message}`, 'error');
            })
            .finally(() => {
                pendingUploads.delete(uploadId);
                progress.delete(uploadId);
                progressViews.delete(uploadId);
                URL.revokeObjectURL(blobUrl);
            });
        pendingUploads.set(uploadId, job);
        return { type: 'video', attrs: { src: blobUrl, uploadId } };
    });

    const chain = editor.chain().focus();
    if (pos === null) chain.insertContent(nodes);
    else chain.insertContentAt(pos, nodes);
    chain.run();
    return true;
};

export const waitForVideoUploads = () => Promise.all(Array.from(pendingUploads.values()));
export const hasPendingVideoUploads = () => pendingUploads.size > 0;

// 저장용 JSON 정리: 업로드 상태값 제거, 완료된 업로드 주소로 교체
export const finalizeVideoAttrs = (attrs) => {
    const next = { ...attrs };
    if (next.uploadId && uploadedUrls.has(next.uploadId)) next.src = uploadedUrls.get(next.uploadId);
    delete next.uploadId;
    return next;
};

export const Video = Node.create({
    name: 'video',
    group: 'block',
    atom: true,
    draggable: true,
    selectable: true,

    addOptions() {
        return { api: null, notify: null };
    },

    addStorage() {
        return { api: this.options.api, notify: this.options.notify };
    },

    addAttributes() {
        return {
            src: { default: '' },
            caption: { default: '' },
            uploadId: { default: null, rendered: false },
        };
    },

    parseHTML() {
        return [
            {
                tag: 'figure[data-type="video"]',
                getAttrs: (el) => ({
                    src: el.querySelector('video')?.getAttribute('src') || '',
                    caption: el.querySelector('figcaption')?.textContent || '',
                }),
            },
        ];
    },

    renderHTML({ node }) {
        const { src, caption } = node.attrs;
        return [
            'figure',
            mergeAttributes({ 'data-type': 'video' }),
            ['video', { src, controls: '' }],
            ['figcaption', {}, caption || ''],
        ];
    },

    addProseMirrorPlugins() {
        const editor = this.editor;
        return [
            new Plugin({
                key: new PluginKey('mjVideoPasteDrop'),
                props: {
                    handlePaste: (view, event) => {
                        const files = Array.from(event.clipboardData?.files || []);
                        if (!files.some(isVideoFile)) return false;
                        event.preventDefault();
                        insertVideoFiles(editor, files);
                        return true;
                    },
                    handleDrop: (view, event, slice, moved) => {
                        if (moved) return false;
                        const files = Array.from(event.dataTransfer?.files || []);
                        if (!files.some(isVideoFile)) return false;
                        event.preventDefault();
                        const coords = view.posAtCoords({ left: event.clientX, top: event.clientY });
                        let pos = coords ? coords.pos : null;
                        if (pos !== null) {
                            const $pos = view.state.doc.resolve(pos);
                            pos = $pos.depth > 0 ? $pos.after(1) : pos;
                        }
                        insertVideoFiles(editor, files, pos);
                        return true;
                    },
                },
            }),
        ];
    },

    addNodeView() {
        return ({ node: initialNode, getPos, editor }) => {
            let node = initialNode;
            const video = h('video', { controls: true, playsinline: true, preload: 'metadata' });
            const loading = h('div', { class: 'mj-video__loading' });
            const caption = h('input', { class: 'mj-img__caption', type: 'text', placeholder: '캡션 입력 (선택)' });
            const dom = h('figure', { class: 'mj-video', 'data-type': 'video' }, [
                h('div', { class: 'mj-video__frame' }, [video, loading]),
                caption,
            ]);

            const setAttrs = (attrs, addToHistory = true) => {
                const pos = getPos();
                if (typeof pos !== 'number') return;
                const tr = editor.state.tr.setNodeMarkup(pos, undefined, { ...node.attrs, ...attrs });
                if (!addToHistory) tr.setMeta('addToHistory', false);
                editor.view.dispatch(tr);
            };

            caption.addEventListener('input', () => setAttrs({ caption: caption.value }, false));
            caption.addEventListener('change', () => setAttrs({ caption: caption.value }));
            caption.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    const pos = getPos();
                    if (typeof pos === 'number') {
                        editor.chain().insertContentAt(pos + node.nodeSize, { type: 'paragraph' }).focus(pos + node.nodeSize + 1).run();
                    }
                }
            });

            const renderProgress = () => {
                const id = node.attrs.uploadId;
                loading.hidden = !id;
                if (id) loading.textContent = `올리는 중… ${progress.get(id) ?? 0}%`;
            };

            const render = () => {
                if (video.getAttribute('src') !== node.attrs.src) video.setAttribute('src', node.attrs.src || '');
                if (node.attrs.uploadId) progressViews.set(node.attrs.uploadId, renderProgress);
                renderProgress();
                if (document.activeElement !== caption) caption.value = node.attrs.caption || '';
            };
            render();

            return {
                dom,
                update: (updated) => {
                    if (updated.type.name !== 'video') return false;
                    node = updated;
                    render();
                    return true;
                },
                // 재생 버튼·탐색 막대는 브라우저가 처리하게 둠
                stopEvent: (event) => event.target === caption || (event.target === video && !event.type.startsWith('drag')),
                ignoreMutation: () => true,
                selectNode: () => dom.classList.add('is-selected'),
                deselectNode: () => dom.classList.remove('is-selected'),
            };
        };
    },
});
