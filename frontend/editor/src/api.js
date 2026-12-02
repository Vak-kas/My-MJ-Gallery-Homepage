// 서버 API 호출 모음 (이미지·동영상 업로드 / URL 미리보기 / 수식 OCR)

// 업로드 전에 브라우저에서 먼저 줄여서 요청 크기를 작게 유지 (서버 앞단 용량 제한 대비)
const shrinkImage = async (blob, maxSide = 2000) => {
    if (!blob || blob.type === 'image/gif') return blob;
    try {
        const bitmap = await createImageBitmap(blob);
        const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
        const canvas = document.createElement('canvas');
        canvas.width = Math.round(bitmap.width * scale);
        canvas.height = Math.round(bitmap.height * scale);
        canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        bitmap.close?.();
        const out = await new Promise((resolve) => canvas.toBlob(resolve, 'image/webp', 0.9));
        return out && out.size < blob.size ? out : blob;
    } catch (_) {
        return blob;
    }
};

const readJson = async (resp) => {
    try {
        return await resp.json();
    } catch (_) {
        return {};
    }
};

export const createApi = ({ uploadUrl, videoUploadUrl, urlPreviewUrl, mathOcrUrl, csrfToken }) => {
    const headers = csrfToken ? { 'X-CSRFToken': csrfToken } : {};

    const uploadImage = async (blob, filename = 'image') => {
        const body = new FormData();
        body.append('image', await shrinkImage(blob), filename);
        const resp = await fetch(uploadUrl, { method: 'POST', body, credentials: 'same-origin', headers });
        const json = await readJson(resp);
        if (!resp.ok || !json.url) {
            throw new Error(json.error || (resp.status === 413 ? '이미지가 너무 큽니다.' : `업로드 실패 (${resp.status})`));
        }
        return json.url;
    };

    // 동영상은 크기가 커서 진행률을 보여 줘야 함 → fetch 대신 XHR (upload.onprogress)
    const uploadVideo = (file, onProgress = () => {}) => new Promise((resolve, reject) => {
        if (!videoUploadUrl) { reject(new Error('동영상 업로드 주소가 없습니다.')); return; }
        const body = new FormData();
        body.append('video', file, file.name || 'video');
        const xhr = new XMLHttpRequest();
        xhr.open('POST', videoUploadUrl);
        xhr.withCredentials = true;
        if (csrfToken) xhr.setRequestHeader('X-CSRFToken', csrfToken);
        xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(Math.min(99, Math.round((e.loaded / e.total) * 100))); };
        xhr.onerror = () => reject(new Error('연결이 끊겼습니다.'));
        xhr.onload = () => {
            let json = {};
            try { json = JSON.parse(xhr.responseText); } catch (_) { /* nginx 오류 페이지 등 */ }
            if (xhr.status >= 200 && xhr.status < 300 && json.url) resolve(json.url);
            else reject(new Error(json.error || (xhr.status === 413 ? '동영상이 너무 큽니다.' : `업로드 실패 (${xhr.status})`)));
        };
        xhr.send(body);
    });

    const uploadDataUrl = async (dataUrl) => uploadImage(await (await fetch(dataUrl)).blob(), 'inline-image');

    const fetchUrlPreview = async (url) => {
        const resp = await fetch(`${urlPreviewUrl}?url=${encodeURIComponent(url)}`, { credentials: 'same-origin' });
        const json = await readJson(resp);
        if (!resp.ok || json.error) throw new Error(json.error || `미리보기 실패 (${resp.status})`);
        return json;
    };

    const mathOcr = async (file) => {
        const body = new FormData();
        body.append('image', file);
        const resp = await fetch(mathOcrUrl, { method: 'POST', body, credentials: 'same-origin', headers });
        const json = await readJson(resp);
        if (!resp.ok || json.error) throw new Error(json.error || `인식 실패 (${resp.status})`);
        return json.latex || '';
    };

    return { uploadImage, uploadVideo, uploadDataUrl, fetchUrlPreview, mathOcr };
};
