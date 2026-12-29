(() => {
  const providerSelect = document.getElementById('providerSelect');
  const healthBadge = document.getElementById('healthBadge');
  const connectBtn = document.getElementById('connectBtn');
  const bargeInBtn = document.getElementById('bargeInBtn');
  const disconnectBtn = document.getElementById('disconnectBtn');
  const localVideo = document.getElementById('localVideo');
  const voiceOrb = document.getElementById('voiceOrb');
  const stageStatus = document.getElementById('stageStatus');
  const sessionMeta = document.getElementById('sessionMeta');
  const toolForm = document.getElementById('toolForm');
  const toolSelect = document.getElementById('toolSelect');
  const addressWrap = document.getElementById('addressWrap');
  const confirmWrap = document.getElementById('confirmWrap');
  const transcript = document.getElementById('transcript');

  let sessionId = null;
  let mediaStream = null;

  function logEntry(text, cls = '') {
    const el = document.createElement('div');
    el.className = `entry ${cls}`.trim();
    el.textContent = text;
    transcript.prepend(el);
  }

  async function checkHealth() {
    try {
      const res = await fetch('/health');
      const data = await res.json();
      healthBadge.textContent = data.status === 'ok' ? 'Gateway OK' : `Gateway: ${data.status}`;
    } catch {
      healthBadge.textContent = 'Gateway Offline';
    }
  }

  async function connectSession() {
    const provider = providerSelect.value;
    const res = await fetch('/auth/session', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ user_id: 'web-client', provider }),
    });
    const data = await res.json();
    sessionId = data.session_id;
    sessionMeta.innerHTML = `<span>Session: <strong>${sessionId.slice(0, 8)}...</strong></span><span>Provider: <strong>${data.provider}</strong> (expires ${data.expires_in}s)</span>`;

    // Attempt local mic/cam capture for WebRTC streaming (graceful fallback if denied)
    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: true });
      localVideo.srcObject = mediaStream;
      stageStatus.textContent = `Connected (${data.provider}) — mic & camera live`;
    } catch {
      stageStatus.textContent = `Session ready (${data.provider}) — media unavailable`;
    }

    // Production SDK hooks:
    // - Primary: @nuancelabs/js-sdk initialized with { token: data.session_token }
    // - Fallback: livekit-client Room().connect(data.endpoint_url, data.session_token)
    voiceOrb.classList.add('is-speaking');
    connectBtn.disabled = true;
    bargeInBtn.disabled = false;
    disconnectBtn.disabled = false;
    logEntry(`Minted short-lived ${data.provider} session token for ${sessionId.slice(0, 8)}...`, 'sys');
  }

  function disconnectSession() {
    if (mediaStream) {
      mediaStream.getTracks().forEach((t) => t.stop());
      mediaStream = null;
      localVideo.srcObject = null;
    }
    sessionId = null;
    voiceOrb.classList.remove('is-speaking');
    stageStatus.textContent = 'Disconnected';
    connectBtn.disabled = false;
    bargeInBtn.disabled = true;
    disconnectBtn.disabled = true;
    logEntry('Session disconnected.', 'sys');
  }

  function handleBargeIn() {
    if (window.speechSynthesis) window.speechSynthesis.cancel();
    voiceOrb.classList.remove('is-speaking');
    stageStatus.textContent = 'Interrupted — listening for user...';
    logEntry('Barge-in triggered: stopped avatar playback immediately.', 'filler');
  }

  toolSelect.addEventListener('change', () => {
    const isWrite = toolSelect.value === 'update_delivery_address';
    addressWrap.hidden = !isWrite;
    confirmWrap.hidden = !isWrite;
  });

  toolForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    const sid = sessionId || 'demo-session';
    const toolName = toolSelect.value;
    const orderId = document.getElementById('orderIdInput').value.trim();
    const args = { order_id: orderId };
    if (toolName === 'update_delivery_address') {
      args.new_address = document.getElementById('addressInput').value.trim();
    }

    // Filler audio pattern keeps avatar responsive while Reasoner runs
    logEntry('Talker filler: "Let me check that for you."', 'filler');
    voiceOrb.classList.add('is-speaking');

    try {
      const res = await fetch('/webhook/tool-call', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_id: sid,
          user_task: document.getElementById('taskInput').value.trim(),
          tool_name: toolName,
          arguments: args,
          confirmed: document.getElementById('confirmedCheck').checked,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      logEntry(`Reasoner (${data.status}, ${data.latency_ms}ms): ${data.spoken_summary}`);
    } catch (err) {
      logEntry(`Error: ${err.message}`, 'sys');
    }
  });

  connectBtn.addEventListener('click', connectSession);
  bargeInBtn.addEventListener('click', handleBargeIn);
  disconnectBtn.addEventListener('click', disconnectSession);
  checkHealth();
})();
