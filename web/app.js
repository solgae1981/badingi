(() => {
  "use strict";

  const MODE_HELP = {
    gemini: "작업 폴더에서 안티그래비티(agy) 양방향 대화 채널(또는 제미나이 CLI)로 요청하고, 질문·보고와 선택 응답을 주고받습니다.",
    shell: "윈도우 파워쉘(맥 테스트 시 터미널 쉘)에서 명령어를 직접 실행합니다. 한글 UTF-8 출력과 실행 정책 우회가 자동 적용됩니다.",
    demo: "외부 도구 없이 대화/상세 로그 분리, 첨부 전달, 오류 완충, 권한 승인·선택 응답을 체험합니다. 키워드: 승인, 선택, 정책, 인코딩, 경로, 긴작업",
  };

  const MODE_PLACEHOLDER = {
    gemini: "예: 현재 폴더의 개발노트를 확인해 줘 (Ctrl+Enter 또는 Cmd+Enter로 전송)",
    shell: "예: python --version 또는 Get-ChildItem (Ctrl+Enter 또는 Cmd+Enter로 실행)",
    demo: "아무 문장이나 '승인', '선택', '정책', '인코딩', '경로', '긴작업'을 입력해 보세요.",
  };

  const els = {
    btnSettingsToggle: document.getElementById("btn-settings-toggle"),
    btnSettingsClose: document.getElementById("btn-settings-close"),
    settingsPanel: document.getElementById("settings-panel"),
    settingsPanelTitle: document.getElementById("settings-panel-title"),
    btnResetSession: document.getElementById("btn-reset-session"),
    btnEnvCheck: document.getElementById("btn-env-check"),
    btnEnvClose: document.getElementById("btn-env-close"),
    envPanel: document.getElementById("env-panel"),
    envPanelTitle: document.getElementById("env-panel-title"),
    envList: document.getElementById("env-list"),
    inputWorkdir: document.getElementById("input-workdir"),
    btnPickFolder: document.getElementById("btn-pick-folder"),
    btnAttachToggle: document.getElementById("btn-attach-toggle"),
    attachPanel: document.getElementById("attach-panel"),
    btnAttachFile: document.getElementById("btn-attach-file"),
    btnAttachUrlToggle: document.getElementById("btn-attach-url-toggle"),
    btnAttachClose: document.getElementById("btn-attach-close"),
    attachUrlRow: document.getElementById("attach-url-row"),
    inputAttachUrl: document.getElementById("input-attach-url"),
    btnAttachUrlAdd: document.getElementById("btn-attach-url-add"),
    attachListWrap: document.getElementById("attach-list-wrap"),
    attachList: document.getElementById("attach-list"),
    modeGemini: document.getElementById("mode-gemini"),
    modeShell: document.getElementById("mode-shell"),
    modeDemo: document.getElementById("mode-demo"),
    modeHelp: document.getElementById("mode-help"),
    geminiOptions: document.getElementById("gemini-options"),
    chkResume: document.getElementById("chk-resume"),
    selectPermissionMode: document.getElementById("select-permission-mode"),
    chkAnnounce: document.getElementById("chk-announce"),
    chkSound: document.getElementById("chk-sound"),
    inputPrompt: document.getElementById("input-prompt"),
    btnRun: document.getElementById("btn-run"),
    btnStop: document.getElementById("btn-stop"),
    statusMessage: document.getElementById("status-message"),
    interactionPanel: document.getElementById("interaction-panel"),
    interactionTitle: document.getElementById("interaction-title"),
    interactionSummary: document.getElementById("interaction-summary"),
    interactionDetail: document.getElementById("interaction-detail"),
    interactionHint: document.getElementById("interaction-hint"),
    interactionActions: document.getElementById("interaction-actions"),
    errorGuidePanel: document.getElementById("error-guide-panel"),
    errorGuideTitle: document.getElementById("error-guide-title"),
    errorGuideCause: document.getElementById("error-guide-cause"),
    errorGuideSolutions: document.getElementById("error-guide-solutions"),
    btnCopyChat: document.getElementById("btn-copy-chat"),
    btnClearLog: document.getElementById("btn-clear-log"),
    chatOutput: document.getElementById("chat-output"),
    btnDetailToggle: document.getElementById("btn-detail-toggle"),
    detailLogPanel: document.getElementById("detail-log-panel"),
    detailLogTitle: document.getElementById("detail-log-title"),
    btnCopyDetail: document.getElementById("btn-copy-detail"),
    detailLogOutput: document.getElementById("detail-log-output"),
    btnDetailClose: document.getElementById("btn-detail-close"),
    btnShutdown: document.getElementById("btn-shutdown"),
    liveAnnouncer: document.getElementById("live-announcer"),
  };

  let eventSource = null;
  let heartbeatTimer = null;
  let audioCtx = null;
  let isRunning = false;
  let lastRunnerState = "idle";
  let isShuttingDown = false;
  let announceBuffer = [];
  let announceTimer = null;
  let closingSent = false;
  let attachments = [];
  let activeInteraction = null;

  // 저작권 없는 순수 Web Audio API 합성 상태 효과음
  function getAudioContext() {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return null;
    if (!audioCtx) {
      audioCtx = new AudioCtx();
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
    return audioCtx;
  }

  function playToneSequence(notes) {
    if (!els.chkSound || !els.chkSound.checked) return;
    try {
      const ctx = getAudioContext();
      if (!ctx) return;
      let startAt = ctx.currentTime + 0.01;
      for (const note of notes) {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = note.type || "sine";
        osc.frequency.setValueAtTime(note.freq, startAt);

        const vol = note.gain || 0.11;
        const dur = note.duration || 0.09;
        gain.gain.setValueAtTime(0.0001, startAt);
        gain.gain.exponentialRampToValueAtTime(vol, startAt + 0.012);
        gain.gain.exponentialRampToValueAtTime(0.0001, startAt + dur);

        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(startAt);
        osc.stop(startAt + dur + 0.015);
        startAt += dur + (note.gap || 0.025);
      }
    } catch (_err) {
      // 오디오 장치가 없거나 브라우저 정책으로 재생 불가한 경우 조용히 무시
    }
  }

  function playStatusSound(kind) {
    if (kind === "start") {
      playToneSequence([
        { freq: 523.25, duration: 0.065, gain: 0.09, type: "sine" },
        { freq: 659.25, duration: 0.085, gain: 0.10, type: "sine" },
      ]);
    } else if (kind === "done") {
      playToneSequence([
        { freq: 523.25, duration: 0.07, gain: 0.10, type: "sine" },
        { freq: 659.25, duration: 0.07, gain: 0.10, type: "sine" },
        { freq: 783.99, duration: 0.13, gain: 0.11, type: "sine" },
      ]);
    } else if (kind === "stopped") {
      playToneSequence([
        { freq: 493.88, duration: 0.085, gain: 0.10, type: "triangle" },
        { freq: 392.00, duration: 0.11, gain: 0.10, type: "triangle" },
      ]);
    } else if (kind === "error") {
      playToneSequence([
        { freq: 311.13, duration: 0.11, gain: 0.12, type: "triangle", gap: 0.04 },
        { freq: 233.08, duration: 0.15, gain: 0.12, type: "triangle" },
      ]);
    } else if (kind === "attention") {
      playToneSequence([
        { freq: 587.33, duration: 0.09, gain: 0.11, type: "sine", gap: 0.04 },
        { freq: 880.0, duration: 0.14, gain: 0.11, type: "sine" },
      ]);
    } else if (kind === "toggle") {
      playToneSequence([
        { freq: 659.25, duration: 0.07, gain: 0.09, type: "sine" },
      ]);
    }
  }

  function normalizePermissionValue(raw) {
    if (raw === "default" || raw === "plan") return "default";
    if (raw === "auto_all") return "auto_all";
    return "auto";
  }

  function getSelectedMode() {
    if (els.modeShell.checked) return "shell";
    if (els.modeDemo.checked) return "demo";
    return "gemini";
  }

  function setSelectedMode(mode) {
    const valid = mode === "shell" || mode === "demo" ? mode : "gemini";
    els.modeGemini.checked = valid === "gemini";
    els.modeShell.checked = valid === "shell";
    els.modeDemo.checked = valid === "demo";
    els.modeHelp.textContent = MODE_HELP[valid];
    els.inputPrompt.placeholder = MODE_PLACEHOLDER[valid];
    els.geminiOptions.hidden = valid !== "gemini";
    els.btnRun.textContent = valid === "shell" ? "실행" : "전송";
  }

  function setSettingsOpen(open, shouldFocus) {
    els.settingsPanel.hidden = !open;
    els.btnSettingsToggle.setAttribute("aria-expanded", open ? "true" : "false");
    if (open && shouldFocus && els.settingsPanelTitle) {
      els.settingsPanelTitle.focus();
    } else if (!open && shouldFocus && els.btnSettingsToggle) {
      els.btnSettingsToggle.focus();
    }
  }

  function setDetailOpen(open, shouldFocus) {
    els.detailLogPanel.hidden = !open;
    els.btnDetailToggle.setAttribute("aria-expanded", open ? "true" : "false");
    els.btnDetailToggle.textContent = open ? "작업 상세 로그 접기" : "작업 상세 로그 보기";
    if (open && shouldFocus && els.detailLogTitle) {
      els.detailLogTitle.focus();
    } else if (!open && shouldFocus && els.btnDetailToggle) {
      els.btnDetailToggle.focus();
    }
  }

  function updateAttachToggleLabel() {
    if (!els.btnAttachToggle) return;
    if (attachments.length > 0) {
      els.btnAttachToggle.textContent = `첨부하기 (${attachments.length}개)`;
    } else {
      els.btnAttachToggle.textContent = "첨부하기";
    }
  }

  function setAttachOpen(open, shouldFocus) {
    els.attachPanel.hidden = !open;
    els.btnAttachToggle.setAttribute("aria-expanded", open ? "true" : "false");
    if (!open) {
      els.attachUrlRow.hidden = true;
      els.btnAttachUrlToggle.setAttribute("aria-expanded", "false");
    }
    if (open && shouldFocus && els.btnAttachFile) {
      els.btnAttachFile.focus();
    } else if (!open && shouldFocus && els.btnAttachToggle) {
      els.btnAttachToggle.focus();
    }
  }

  function extractBaseName(pathStr) {
    const cleaned = String(pathStr || "").replace(/[\\/]+$/, "");
    const parts = cleaned.split(/[\\/]/);
    return parts[parts.length - 1] || cleaned;
  }

  function renderAttachments() {
    updateAttachToggleLabel();
    els.attachList.innerHTML = "";
    if (attachments.length === 0) {
      els.attachListWrap.hidden = true;
      return;
    }
    attachments.forEach((item, index) => {
      const li = document.createElement("li");
      li.className = "attach-item";

      const span = document.createElement("span");
      span.className = "attach-item-text";
      const prefix = item.type === "file" ? "파일" : "URL";
      span.textContent = `${prefix}: ${item.label}`;
      if (item.type === "file" && item.value !== item.label) {
        span.title = item.value;
      }

      const btnRemove = document.createElement("button");
      btnRemove.type = "button";
      btnRemove.className = "btn btn-small";
      btnRemove.textContent = "제거";
      btnRemove.setAttribute("aria-label", `${item.label} 첨부 제거`);
      btnRemove.addEventListener("click", () => {
        const removed = attachments.splice(index, 1)[0];
        renderAttachments();
        if (removed) {
          announceOnce(`${removed.label} 첨부를 제거했습니다.`);
        }
        if (attachments.length === 0 && els.btnAttachToggle) {
          els.btnAttachToggle.focus();
        }
      });

      li.appendChild(span);
      li.appendChild(btnRemove);
      els.attachList.appendChild(li);
    });
    els.attachListWrap.hidden = false;
  }

  function addAttachments(newItems) {
    let addedCount = 0;
    for (const item of newItems) {
      const exists = attachments.some(
        (cur) => cur.type === item.type && cur.value.toLowerCase() === item.value.toLowerCase()
      );
      if (!exists && attachments.length < 20) {
        attachments.push(item);
        addedCount += 1;
      }
    }
    renderAttachments();
    return addedCount;
  }

  function updateStatus(state, message) {
    isRunning = state === "running" || state === "waiting_input";
    els.statusMessage.textContent = message || "대기 중입니다.";
    els.statusMessage.classList.remove("is-running", "is-error", "is-done", "is-waiting");
    if (state === "running") {
      els.statusMessage.classList.add("is-running");
    } else if (state === "waiting_input") {
      els.statusMessage.classList.add("is-waiting");
    } else if (state === "error") {
      els.statusMessage.classList.add("is-error");
    } else if (state === "done") {
      els.statusMessage.classList.add("is-done");
    }
    els.btnRun.disabled = isRunning;
    els.btnStop.disabled = !isRunning;
    if (els.btnResetSession) {
      els.btnResetSession.disabled = isRunning;
    }
  }

  async function handleInteractionChoice(requestId, optionId, cancel) {
    if (!els.interactionActions) return;
    els.interactionActions.querySelectorAll("button").forEach((btn) => {
      btn.disabled = true;
    });
    const { ok, data } = await apiJson("/api/interact", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        request_id: requestId,
        option_id: optionId || "",
        cancel: Boolean(cancel),
      }),
    });
    if (!ok || !data.ok) {
      updateStatus("error", (data && data.error) || "선택을 전달하지 못했습니다.");
      return;
    }
    renderInteraction(null, false);
  }

  function renderInteraction(interaction, shouldFocus) {
    if (!els.interactionPanel) return;
    activeInteraction = interaction || null;
    if (!interaction) {
      els.interactionPanel.hidden = true;
      els.interactionTitle.textContent = "선택 응답 요청";
      els.interactionSummary.textContent = "";
      els.interactionDetail.textContent = "";
      els.interactionDetail.hidden = true;
      els.interactionActions.innerHTML = "";
      return;
    }

    els.interactionTitle.textContent = interaction.title || "선택 응답 요청";
    els.interactionSummary.textContent = interaction.summary || "";
    const detailText = (interaction.detail || "").trim();
    if (detailText) {
      els.interactionDetail.textContent = detailText;
      els.interactionDetail.hidden = false;
    } else {
      els.interactionDetail.textContent = "";
      els.interactionDetail.hidden = true;
    }

    els.interactionActions.innerHTML = "";
    const options = Array.isArray(interaction.options) ? interaction.options : [];
    const reqId = interaction.request_id || "";
    options.forEach((opt, idx) => {
      const num = opt.index || (idx + 1);
      const btn = document.createElement("button");
      btn.type = "button";
      const kind = String(opt.kind || "").toLowerCase();
      if (kind.includes("allow")) {
        btn.className = "btn btn-primary";
      } else if (kind.includes("reject")) {
        btn.className = "btn btn-danger";
      } else if (idx === 0) {
        btn.className = "btn btn-primary";
      } else {
        btn.className = "btn btn-secondary";
      }
      const label = opt.label || opt.raw_name || opt.option_id || "선택";
      btn.textContent = `${num}. ${label}`;
      btn.dataset.optionIndex = String(num);
      btn.dataset.optionId = opt.option_id || "";
      btn.addEventListener("click", () => {
        handleInteractionChoice(reqId, opt.option_id || "", false);
      });
      els.interactionActions.appendChild(btn);
    });

    if (els.interactionHint) {
      const maxNum = Math.min(options.length, 9);
      els.interactionHint.textContent =
        maxNum > 0
          ? `번호 버튼을 누르거나 숫자 키(1~${maxNum})로 바로 선택할 수 있습니다.`
          : "";
      els.interactionHint.hidden = maxNum === 0;
    }

    els.interactionPanel.hidden = false;
    if (shouldFocus && els.interactionTitle) {
      els.interactionTitle.focus();
    }
  }

  function renderErrorGuide(guide) {
    if (!guide) {
      els.errorGuidePanel.hidden = true;
      els.errorGuideTitle.textContent = "오류 완충 안내";
      els.errorGuideCause.textContent = "";
      els.errorGuideSolutions.innerHTML = "";
      return;
    }
    els.errorGuideTitle.textContent = `오류 완충 안내: ${guide.title || "오류 감지"}`;
    els.errorGuideCause.textContent = guide.cause || "";
    els.errorGuideSolutions.innerHTML = "";
    const solutions = Array.isArray(guide.solutions) ? guide.solutions : [];
    for (const sol of solutions) {
      const li = document.createElement("li");
      li.textContent = sol;
      els.errorGuideSolutions.appendChild(li);
    }
    els.errorGuidePanel.hidden = false;
  }

  function formatDetailLine(entry) {
    if (!entry || !entry.text) return "";
    if (entry.stream === "stderr") {
      return `[오류] ${entry.text}`;
    }
    return entry.text;
  }

  function formatChatLine(entry) {
    if (!entry || !entry.text) return "";
    if (entry.stream === "stderr") {
      return `[오류] ${entry.text}`;
    }
    return entry.text;
  }

  function appendTextareaLine(textareaEl, line) {
    if (!textareaEl || !line) return;
    if (textareaEl.value) {
      textareaEl.value += "\n" + line;
    } else {
      textareaEl.value = line;
    }
    textareaEl.scrollTop = textareaEl.scrollHeight;
  }

  function appendLogEntry(entry, shouldAnnounce) {
    if (!entry || !entry.text) return;
    const detailLine = formatDetailLine(entry);
    appendTextareaLine(els.detailLogOutput, detailLine);

    const isChat =
      entry.channel === "chat" ||
      (!entry.channel && entry.stream !== "system");

    if (isChat) {
      const chatLine = formatChatLine(entry);
      if (entry.stream === "user" && els.chatOutput.value) {
        els.chatOutput.value += "\n";
      }
      appendTextareaLine(els.chatOutput, chatLine);

      if (
        shouldAnnounce &&
        els.chkAnnounce.checked &&
        entry.stream !== "user" &&
        entry.stream !== "system"
      ) {
        queueAnnouncement(chatLine);
      }
    }
  }

  function queueAnnouncement(text) {
    announceBuffer.push(text);
    if (announceBuffer.length > 5) {
      announceBuffer = announceBuffer.slice(-5);
    }
    if (announceTimer) return;
    announceTimer = window.setTimeout(() => {
      const combined = announceBuffer.join(" / ");
      announceBuffer = [];
      announceTimer = null;
      els.liveAnnouncer.textContent = "";
      window.setTimeout(() => {
        els.liveAnnouncer.textContent = combined;
      }, 20);
    }, 300);
  }

  function announceOnce(text) {
    els.liveAnnouncer.textContent = "";
    window.setTimeout(() => {
      els.liveAnnouncer.textContent = text;
    }, 20);
  }

  function renderEnvItems(envData) {
    els.envList.innerHTML = "";
    const items = (envData && Array.isArray(envData.items)) ? envData.items : [];
    for (const item of items) {
      const li = document.createElement("li");
      li.textContent = `${item.name} (${item.status}): ${item.detail}`;
      els.envList.appendChild(li);
    }
    els.envPanel.hidden = false;
  }

  async function apiJson(url, options) {
    const res = await fetch(url, options);
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data };
  }

  async function saveSettings(partial) {
    try {
      await apiJson("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(partial),
      });
    } catch (_err) {
      // 설정 저장 실패 시 화면 흐름은 유지
    }
  }

  async function loadInitialState() {
    try {
      const { ok, data } = await apiJson("/api/state");
      if (!ok || !data.ok) {
        updateStatus("error", "초기 상태를 불러오지 못했습니다.");
        return;
      }
      const cfg = data.settings || {};
      const env = data.env || {};
      const snap = data.runner || {};

      els.inputWorkdir.value = cfg.workdir || "";
      els.chkResume.checked = cfg.resume_session !== false;
      if (els.selectPermissionMode) {
        els.selectPermissionMode.value = normalizePermissionValue(cfg.permission_mode);
      }
      els.chkAnnounce.checked = cfg.announce_lines !== false;
      if (els.chkSound) {
        els.chkSound.checked = cfg.sound_enabled !== false;
      }

      setSelectedMode(cfg.mode || (env.gemini_available ? "gemini" : "demo"));

      els.chatOutput.value = "";
      els.detailLogOutput.value = "";
      const logs = Array.isArray(snap.logs) ? snap.logs : [];
      for (const entry of logs) {
        appendLogEntry(entry, false);
      }
      renderErrorGuide(snap.error_guide || null);
      renderInteraction(snap.pending_interaction || null, false);
      lastRunnerState = snap.state || "idle";
      updateStatus(lastRunnerState, snap.status_message || "대기 중입니다.");
    } catch (_err) {
      updateStatus("error", "로컬 서버에 연결하지 못했습니다.");
    }
  }

  function connectStream() {
    if (eventSource) {
      eventSource.close();
    }
    eventSource = new EventSource("/api/stream");
    eventSource.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "line") {
          appendLogEntry(msg, true);
        } else if (msg.type === "status") {
          const nextState = msg.state || "idle";
          const prevState = lastRunnerState;
          lastRunnerState = nextState;
          updateStatus(nextState, msg.status_message);
          if (nextState === "running" && prevState !== "running" && prevState !== "waiting_input") {
            playStatusSound("start");
          } else if (nextState === "waiting_input" && prevState !== "waiting_input") {
            playStatusSound("attention");
          } else if (nextState === "done" && (prevState === "running" || prevState === "waiting_input")) {
            playStatusSound("done");
          } else if (nextState === "stopped" && prevState !== "stopped") {
            playStatusSound("stopped");
          } else if (nextState === "error" && prevState !== "error") {
            playStatusSound("error");
          }
        } else if (msg.type === "interaction") {
          renderInteraction(msg.interaction || null, Boolean(msg.interaction));
        } else if (msg.type === "error_guide") {
          renderErrorGuide(msg.error_guide);
        } else if (msg.type === "cleared") {
          els.chatOutput.value = "";
          els.detailLogOutput.value = "";
          renderErrorGuide(null);
          updateStatus(msg.state || "idle", msg.status_message || "대화 기록을 비웠습니다.");
        } else if (msg.type === "shutdown") {
          enterShutdownState(msg.message);
        }
      } catch (_err) {
        // 잘못된 이벤트 무시
      }
    };
    eventSource.onerror = () => {
      // 자동 재연결은 브라우저 EventSource가 처리
    };
  }

  async function handleRun() {
    if (isRunning || isShuttingDown) return;
    if (els.chkSound && els.chkSound.checked) {
      getAudioContext();
    }
    const prompt = els.inputPrompt.value.trim();
    const workdir = els.inputWorkdir.value.trim();
    const mode = getSelectedMode();
    const resumeSession = Boolean(els.chkResume.checked);
    const permissionMode = (els.selectPermissionMode && els.selectPermissionMode.value) || "auto";

    if (!prompt) {
      const msg =
        attachments.length > 0
          ? "첨부한 자료로 어떤 작업을 할지 요청 내용을 입력해 주세요."
          : "요청 내용이나 실행할 명령어를 입력해 주세요.";
      updateStatus("error", msg);
      els.inputPrompt.focus();
      return;
    }

    const payloadAttachments = attachments.map((item) => ({
      type: item.type,
      value: item.value,
      label: item.label,
    }));

    const { ok, data } = await apiJson("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode,
        prompt,
        workdir,
        resume_session: resumeSession,
        permission_mode: permissionMode,
        attachments: payloadAttachments,
      }),
    });

    if (!ok || !data.ok) {
      updateStatus("error", data.error || "작업을 시작하지 못했습니다.");
      playStatusSound("error");
      return;
    }
    if (data.workdir) {
      els.inputWorkdir.value = data.workdir;
    }
    // 전송 성공 후 다음 입력·답변을 위해 입력창과 첨부 목록을 비움
    els.inputPrompt.value = "";
    if (attachments.length > 0) {
      attachments = [];
      renderAttachments();
      setAttachOpen(false, false);
    }
  }

  async function handleStop() {
    if (!isRunning) return;
    if (els.chkSound && els.chkSound.checked) {
      getAudioContext();
    }
    await apiJson("/api/stop", { method: "POST" });
  }

  async function handlePickFolder() {
    updateStatus("idle", "폴더 선택 창을 여는 중입니다.");
    const { ok, data } = await apiJson("/api/pick-folder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ workdir: els.inputWorkdir.value.trim() }),
    });
    if (ok && data.ok && data.path) {
      els.inputWorkdir.value = data.path;
      updateStatus("done", `작업 폴더를 변경했습니다: ${data.path}`);
    } else if (data && data.cancelled) {
      updateStatus("idle", "폴더 선택을 취소했습니다.");
    } else {
      updateStatus("error", (data && data.message) || "폴더를 선택하지 못했습니다.");
    }
  }

  async function handleAttachFile() {
    if (isShuttingDown) return;
    updateStatus("idle", "파일 선택 창을 여는 중입니다.");
    const { ok, data } = await apiJson("/api/pick-file", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ workdir: els.inputWorkdir.value.trim() }),
    });
    if (ok && data.ok && Array.isArray(data.paths) && data.paths.length > 0) {
      const items = data.paths.map((p) => ({
        type: "file",
        value: p,
        label: extractBaseName(p),
      }));
      const added = addAttachments(items);
      const msg =
        added > 0
          ? `파일 ${added}개를 첨부했습니다.`
          : "이미 첨부된 파일입니다.";
      updateStatus("done", msg);
      announceOnce(msg);
    } else if (data && data.cancelled) {
      updateStatus("idle", "파일 선택을 취소했습니다.");
    } else {
      updateStatus("error", (data && data.message) || "파일을 선택하지 못했습니다.");
    }
  }

  function handleAddUrlAttachment() {
    const raw = (els.inputAttachUrl.value || "").trim();
    if (!raw) {
      announceOnce("첨부할 웹 주소를 입력해 주세요.");
      els.inputAttachUrl.focus();
      return;
    }
    let normalized = raw;
    if (!/^https?:\/\//i.test(normalized)) {
      normalized = `https://${normalized}`;
    }
    try {
      new URL(normalized);
    } catch (_err) {
      updateStatus("error", "올바른 웹 주소(URL) 형식이 아닙니다.");
      els.inputAttachUrl.focus();
      return;
    }
    const added = addAttachments([{ type: "url", value: normalized, label: normalized }]);
    els.inputAttachUrl.value = "";
    const msg = added > 0 ? `URL을 첨부했습니다: ${normalized}` : "이미 첨부된 URL입니다.";
    updateStatus("done", msg);
    announceOnce(msg);
    els.inputAttachUrl.focus();
  }

  async function handleResetSession() {
    if (isRunning || isShuttingDown) return;
    const { ok, data } = await apiJson("/api/reset-session", { method: "POST" });
    if (ok && data.ok) {
      updateStatus("done", data.message || "새 대화를 시작할 준비가 되었습니다.");
      announceOnce("새 대화를 시작합니다.");
    } else {
      updateStatus("error", (data && data.error) || "새 대화를 시작하지 못했습니다.");
    }
  }

  async function handleEnvCheck() {
    if (isShuttingDown) return;
    const workdir = encodeURIComponent(els.inputWorkdir.value.trim());
    const { ok, data } = await apiJson(`/api/env-check?workdir=${workdir}`);
    if (ok && data.ok) {
      renderEnvItems(data.env);
      updateStatus("done", "환경 체크 결과를 표시했습니다. 아래 항목을 확인한 뒤 환경 체크 닫기 버튼을 눌러 주세요.");
      if (els.envPanelTitle) {
        els.envPanelTitle.focus();
      }
    } else {
      updateStatus("error", "환경 체크를 실행하지 못했습니다.");
    }
  }

  async function handleClearLog() {
    await apiJson("/api/clear-log", { method: "POST" });
  }

  async function copyTextareaText(textareaEl, emptyMsg, doneMsg) {
    const text = textareaEl ? textareaEl.value : "";
    if (!text) {
      announceOnce(emptyMsg);
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      announceOnce(doneMsg);
    } catch (_err) {
      textareaEl.focus();
      textareaEl.select();
      document.execCommand("copy");
      announceOnce(doneMsg);
    }
  }

  function enterShutdownState(message) {
    if (isShuttingDown) return;
    isShuttingDown = true;
    closingSent = true;
    if (heartbeatTimer) {
      window.clearInterval(heartbeatTimer);
      heartbeatTimer = null;
    }
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    const finalMsg =
      message ||
      "바딩이 로컬 서버가 안전하게 종료되었습니다. 다른 프로그램은 그대로 유지되며, 이 브라우저 탭(Ctrl+W)만 닫아 주세요.";
    renderInteraction(null, false);
    updateStatus("idle", finalMsg);
    announceOnce(finalMsg);
    const controlsToDisable = [
      els.btnSettingsToggle,
      els.btnSettingsClose,
      els.btnResetSession,
      els.btnEnvCheck,
      els.btnEnvClose,
      els.btnPickFolder,
      els.btnAttachToggle,
      els.btnAttachFile,
      els.btnAttachUrlToggle,
      els.btnAttachClose,
      els.btnAttachUrlAdd,
      els.inputAttachUrl,
      els.btnRun,
      els.btnStop,
      els.btnCopyChat,
      els.btnClearLog,
      els.btnDetailToggle,
      els.btnCopyDetail,
      els.btnDetailClose,
      els.btnShutdown,
      els.inputWorkdir,
      els.inputPrompt,
      els.selectPermissionMode,
      els.chkResume,
      els.chkAnnounce,
      els.chkSound,
      els.modeGemini,
      els.modeShell,
      els.modeDemo,
    ];
    for (const ctrl of controlsToDisable) {
      if (ctrl) ctrl.disabled = true;
    }
  }

  async function handleShutdown() {
    if (isShuttingDown) return;
    closingSent = true;
    let msg =
      "바딩이 로컬 서버가 안전하게 종료되었습니다. 다른 프로그램은 그대로 유지되며, 이 브라우저 탭(Ctrl+W)만 닫아 주세요.";
    try {
      const { data } = await apiJson("/shutdown", { method: "POST" });
      if (data && data.message) {
        msg = data.message;
      }
    } catch (_err) {
      // 이미 종료됨
    }
    enterShutdownState(msg);
  }

  function setupClickDelegation() {
    document.querySelectorAll("[data-focus-target]").forEach((el) => {
      el.addEventListener("click", () => {
        const target = document.getElementById(el.getAttribute("data-focus-target"));
        if (target) target.focus();
      });
    });

    document.querySelectorAll("[data-check-target]").forEach((el) => {
      el.addEventListener("click", (ev) => {
        const target = document.getElementById(el.getAttribute("data-check-target"));
        if (!target || ev.target === target) return;
        target.focus();
        if (target.type === "checkbox") {
          target.checked = !target.checked;
          target.dispatchEvent(new Event("change", { bubbles: true }));
        } else if (target.type === "radio") {
          target.checked = true;
          target.dispatchEvent(new Event("change", { bubbles: true }));
        }
      });
    });
  }

  function setupEvents() {
    setupClickDelegation();

    els.btnSettingsToggle.addEventListener("click", () => {
      const willOpen = els.settingsPanel.hidden;
      setSettingsOpen(willOpen, true);
    });
    els.btnSettingsClose.addEventListener("click", () => {
      setSettingsOpen(false, true);
    });

    els.btnAttachToggle.addEventListener("click", () => {
      const willOpen = els.attachPanel.hidden;
      setAttachOpen(willOpen, true);
    });
    els.btnAttachClose.addEventListener("click", () => {
      setAttachOpen(false, true);
    });
    els.btnAttachFile.addEventListener("click", handleAttachFile);
    els.btnAttachUrlToggle.addEventListener("click", () => {
      const willOpen = els.attachUrlRow.hidden;
      els.attachUrlRow.hidden = !willOpen;
      els.btnAttachUrlToggle.setAttribute("aria-expanded", willOpen ? "true" : "false");
      if (willOpen && els.inputAttachUrl) {
        els.inputAttachUrl.focus();
      }
    });
    els.btnAttachUrlAdd.addEventListener("click", handleAddUrlAttachment);
    els.inputAttachUrl.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        handleAddUrlAttachment();
      }
    });

    els.btnDetailToggle.addEventListener("click", () => {
      const willOpen = els.detailLogPanel.hidden;
      setDetailOpen(willOpen, true);
    });
    els.btnDetailClose.addEventListener("click", () => {
      setDetailOpen(false, true);
    });

    // 선택 응답 패널에 포커스가 있을 때 숫자 키(1~9)로 즉시 선택
    els.interactionPanel.addEventListener("keydown", (ev) => {
      if (!activeInteraction || els.interactionPanel.hidden) return;
      if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
      const tag = (ev.target && ev.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      if (/^[1-9]$/.test(ev.key)) {
        const idx = parseInt(ev.key, 10);
        const options = Array.isArray(activeInteraction.options) ? activeInteraction.options : [];
        const matched = options.find((opt, i) => (opt.index || (i + 1)) === idx);
        if (matched) {
          ev.preventDefault();
          handleInteractionChoice(activeInteraction.request_id || "", matched.option_id || "", false);
        }
      }
    });

    [els.modeGemini, els.modeShell, els.modeDemo].forEach((radio) => {
      radio.addEventListener("change", () => {
        const mode = getSelectedMode();
        setSelectedMode(mode);
        saveSettings({ mode });
      });
    });

    els.chkResume.addEventListener("change", () => {
      saveSettings({ resume_session: Boolean(els.chkResume.checked) });
    });

    if (els.selectPermissionMode) {
      els.selectPermissionMode.addEventListener("change", () => {
        saveSettings({ permission_mode: els.selectPermissionMode.value });
      });
    }

    els.chkAnnounce.addEventListener("change", () => {
      saveSettings({ announce_lines: Boolean(els.chkAnnounce.checked) });
    });

    if (els.chkSound) {
      els.chkSound.addEventListener("change", () => {
        const enabled = Boolean(els.chkSound.checked);
        saveSettings({ sound_enabled: enabled });
        if (enabled) {
          playStatusSound("toggle");
        }
      });
    }

    els.inputWorkdir.addEventListener("change", () => {
      saveSettings({ workdir: els.inputWorkdir.value.trim() });
    });

    els.inputPrompt.addEventListener("keydown", (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") {
        ev.preventDefault();
        handleRun();
      }
    });

    els.btnRun.addEventListener("click", handleRun);
    els.btnStop.addEventListener("click", handleStop);
    els.btnPickFolder.addEventListener("click", handlePickFolder);
    els.btnResetSession.addEventListener("click", handleResetSession);
    els.btnEnvCheck.addEventListener("click", handleEnvCheck);
    els.btnEnvClose.addEventListener("click", () => {
      els.envPanel.hidden = true;
      els.btnEnvCheck.focus();
    });
    els.btnCopyChat.addEventListener("click", () => {
      copyTextareaText(els.chatOutput, "복사할 대화 내용이 없습니다.", "대화 내용을 클립보드에 복사했습니다.");
    });
    els.btnCopyDetail.addEventListener("click", () => {
      copyTextareaText(els.detailLogOutput, "복사할 상세 로그가 없습니다.", "작업 상세 로그를 클립보드에 복사했습니다.");
    });
    els.btnClearLog.addEventListener("click", handleClearLog);
    els.btnShutdown.addEventListener("click", handleShutdown);

    // 생존 신호(heartbeat) 전송 (20초 주기)
    heartbeatTimer = window.setInterval(() => {
      if (closingSent || isShuttingDown) return;
      fetch("/heartbeat", { method: "POST" }).catch(() => {});
    }, 20000);

    // 브라우저 창/탭 닫힘 감지 (새로고침 시 5초 유예 내 재접속으로 자동 취소)
    const notifyClosing = () => {
      if (closingSent) return;
      closingSent = true;
      if (navigator.sendBeacon) {
        navigator.sendBeacon("/closing", "");
      } else {
        fetch("/closing", { method: "POST", keepalive: true }).catch(() => {});
      }
    };
    window.addEventListener("pagehide", notifyClosing);
    window.addEventListener("beforeunload", notifyClosing);
  }

  setupEvents();
  loadInitialState().then(() => {
    connectStream();
  });
})();
