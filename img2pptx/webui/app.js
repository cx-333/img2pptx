const $ = id => document.getElementById(id);
let sourceURL, previewURL;
const urls = [];
function backend() { return $('backend').value.trim().replace(/\/$/, '') || location.origin; }
async function request(url, options = {}) {
  const response = await fetch(url, {...options, signal: AbortSignal.timeout(30000)});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}
function readFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}
$('file').onchange = () => {
  if (sourceURL) URL.revokeObjectURL(sourceURL);
  if ($('file').files[0]) {
    sourceURL = URL.createObjectURL($('file').files[0]);
    $('source').src = sourceURL; $('source').hidden = false;
  }
};
$('convert').onsubmit = async event => {
  event.preventDefault();
  $('start').disabled = true; $('downloads').replaceChildren(); $('details').textContent = '';
  $('preview').hidden = true;
  urls.splice(0).forEach(url => URL.revokeObjectURL(url));
  const base = backend();
  try {
    const file = $('file').files[0];
    if (file.size > 10 * 1024 * 1024) throw new Error('图片不得超过 10 MB');
    $('status').textContent = '正在检查服务…';
    if (!(await request(`${base}/api/health`)).ready) throw new Error('转换服务缺少渲染依赖');
    const job = await request(`${base}/api/jobs`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({
      image:await readFile(file), api_key:$('key').value, api_base:$('base').value,
      model:$('model').value, max_rounds:Number($('rounds').value),
      slide_size:$('slide-size').value.trim() || undefined
    })});
    $('key').value = '';
    const deadline = Date.now() + 30 * 60 * 1000;
    while (Date.now() < deadline) {
      const state = await request(`${base}/api/jobs/${job.id}`);
      $('status').textContent = state.status === 'queued' ? '已排队，等待转换…' : '正在识别、构建与校正，请保持页面打开…';
      if (state.status === 'failed') throw new Error(state.error);
      if (state.status === 'completed') {
        const names = {passed:'检查通过，建议抽查文字', conditional:'已生成，请核对待确认项', failed:'已生成诊断结果，质量检查未通过'};
        $('status').textContent = names[state.gate.status] || '转换完成';
        $('details').textContent = JSON.stringify({gate:state.gate, warnings:state.warnings, metrics:state.metrics, timings:state.timings}, null, 2);
        for (const [kind, label, extension] of [['pptx','下载 PPTX','pptx'],['preview','下载预览','png'],['report','下载报告','json']]) {
          const response = await fetch(`${base}/api/jobs/${job.id}/${kind}`);
          if (!response.ok) throw new Error('下载失败');
          const url = URL.createObjectURL(await response.blob()); urls.push(url);
          const link = document.createElement('a'); link.href = url; link.download = `img2pptx.${extension}`; link.textContent = label;
          $('downloads').append(link);
          if (kind === 'preview') { $('preview').src = url; $('preview').hidden = false; }
        }
        return;
      }
      await new Promise(resolve => setTimeout(resolve, 2000));
    }
    throw new Error('等待超过 30 分钟，任务可能仍在后端运行');
  } catch (error) { $('status').textContent = `未完成：${error.message}。跨域部署时请检查后端地址、HTTPS 与 Origin 配置。`; }
  finally { $('start').disabled = false; }
};
