(() => {
  "use strict";

  const MODE_HELP = {
    gemini: "작업 폴더에서 안티그래비티(agy) 양방향 대화 채널(또는 제미나이 CLI)로 요청하고, 실시간 진행과 권한 승인을 주고받습니다.",
    shell: "윈도우 파워쉘(맥 테스트 시 터미널 쉘)에서 명령어를 직접 실행합니다. 한글 UTF-8 출력과 실행 정책 우회가 자동 적용됩니다.",
    demo: "외부 도구 없이 실시간 줄 단위 출력, 중단, 오류 완충, 권한 승인 화면을 체험합니다. 키워드: 정책, 인코딩, 경로, 긴작업, 승인",
  };

  const MODE_PLACEHOLDER = {
    gemini: "예: 현재 폴더에 간단한 파이썬 구구단 프로그램을 만들어 줘 (Ctrl+Enter 또는 Cmd+Enter로 실행)",
    shell: "예: python --version 또는 Get-ChildItem (Ctrl+Enter 또는 Cmd+Enter로 실행)",
    demo: "아무 문장이나 '정책', '인코딩', '경로', '긴작업', '승인'을 입력해 보세요.",
  };

  const els = {
    btnEnvCheck: document.getElementById("btn-env-check"),
    btnEnvClose: document.getElementById("btn-env-close"),
    envPanel: document.getElementById("env-panel"),
    envPanelTitle: document.getElementById("env-panel-title"),
    envList: document.getElementById("env-list"),
    btnShutdown: document.getElementById("btn-shutdown"),
    inputWorkdir: document.getElementById("input-workdir"),
    btnPickFolder: document.getElementById("btn-pick-folder"),
    recentWorkdirRow: document.getElementById("recent-workdir-row"),
    selectRecentWorkdir: document.getElementById("select-recent-workdir"),
    modeGemini: document.getElementById("mode-gemini"),
    modeShell: document.getElementById("mode-shell"),
    modeDemo: document.getElementById("mode-demo"),
    modeHelp: document.getElementById("mode-help"),
    geminiOptions: document.getElementById("gemini-options"),
    chkResume: document.getElementById("chk-resume"),
    selectPermissionMode: document.getElementById("select-permission-mode"),
    inputPrompt: document.getElementById("input-prompt"),
    btnRun: document.getElementById("btn-run"),
    btnStop: document.getElementById("btn-stop"),
    statusMessage: document.getElementById("status-message"),
    interactionPanel: document.getElementById("interaction-panel"),
    interactionTitle: document.getElementById("interaction-title"),
    interactionSummary: document.getElementById("interaction-summary"),
    interactionDetail: document.getElementById("interaction-detail"),
    interactionActions: document.getElementById("interaction-actions"),
    errorGuidePanel: document.getElementById("error-guide-panel"),
    errorGuideTitle: document.getElementById("error-guide-title"),
    errorGuideCause: document.getElementById("error-guide-cause"),
    errorGuideSolutions: document.getElementById("error-guide-solutions"),
    chkAnnounce: document.getElementById("chk-announce"),
    chkSound: document.getElementById("chk-sound"),
    btnCopyLog: document.getElementById("btn-copy-log"),
    btnClearLog: document.getElementById("btn-clear-log"),
    logOutput: document.getElementById("log-output"),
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

  function renderRecentWorkdirs(list, currentWorkdir) {
    if (!els.recentWorkdirRow || !els.selectRecentWorkdir) return;
    const dirs = Array.isArray(list) ? list.filter((d) => typeof d === "string" && d.trim()) : [];
    els.selectRecentWorkdir.innerHTML = "";
    if (dirs.length === 0) {
      els.recentWorkdirRow.hidden = true;
      return;
    }
    for (const dir of dirs) {
      const opt = document.createElement("option");
      opt.value = dir;
      opt.textContent = dir;
      els.selectRecentWorkdir.appendChild(opt);
    }
    if (currentWorkdir && dirs.includes(currentWorkdir)) {
      els.selectRecentWorkdir.value = currentWorkdir;
    }
    els.recentWorkdirRow.hidden = false;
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
    if (!interaction) {
      els.interactionPanel.hidden = true;
      els.interactionTitle.textContent = "권한 승인 요청";
      els.interactionSummary.textContent = "";
      els.interactionDetail.textContent = "";
      els.interactionDetail.hidden = true;
      els.interactionActions.innerHTML = "";
      return;
    }
    els.interactionTitle.textContent = interaction.title || "권한 승인 요청";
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
    for (const opt of options) {
      const btn = document.createElement("button");
      btn.type = "button";
      const kind = String(opt.kind || "").toLowerCase();
      if (kind.includes("allow")) {
        btn.className = "btn btn-primary";
      } else if (kind.includes("reject")) {
        btn.className = "btn btn-danger";
      } else {
        btn.className = "btn btn-secondary";
      }
      btn.textContent = opt.label || opt.raw_name || opt.option_id || "선택";
      btn.addEventListener("click", () => {
        handleInteractionChoice(reqId, opt.option_id || "", false);
      });
      els.interactionActions.appendChild(btn);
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

  function formatLogEntry(entry) {
    if (!entry || !entry.text) return "";
    if (entry.stream === "stderr") {
      return `[오류] ${entry.text}`;
    }
    return entry.text;
  }

  function appendLogEntry(entry, shouldAnnounce) {
    const line = formatLogEntry(entry);
    if (!line) return;
    if (els.logOutput.value) {
      els.logOutput.value += "\n" + line;
    } else {
      els.logOutput.value = line;
    }
    els.logOutput.scrollTop = els.logOutput.scrollHeight;

    if (shouldAnnounce && els.chkAnnounce.checked && entry.stream !== "system") {
      queueAnnouncement(line);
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
      const { ok, data } = await apiJson("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(partial),
      });
      if (ok && data && data.settings && Array.isArray(data.settings.recent_workdirs)) {
        renderRecentWorkdirs(data.settings.recent_workdirs, data.settings.workdir);
      }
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
      renderRecentWorkdirs(cfg.recent_workdirs, cfg.workdir);
      els.chkResume.checked = Boolean(cfg.resume_session);
      if (els.selectPermissionMode) {
        els.selectPermissionMode.value = normalizePermissionValue(cfg.permission_mode);
      }
      els.chkAnnounce.checked = cfg.announce_lines !== false;
      if (els.chkSound) {
        els.chkSound.checked = cfg.sound_enabled !== false;
      }

      // 제미나이 CLI가 없는 환경(예: 맥 초기 테스트)이고 저장된 모드가 기본값일 때 안내 유지
      setSelectedMode(cfg.mode || (env.gemini_available ? "gemini" : "demo"));

      els.logOutput.value = "";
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
          els.logOutput.value = "";
          renderErrorGuide(null);
          updateStatus(msg.state || "idle", msg.status_message || "로그를 비웠습니다.");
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
      updateStatus("error", "요청 내용이나 실행할 명령어를 입력해 주세요.");
      els.inputPrompt.focus();
      return;
    }

    const { ok, data } = await apiJson("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode,
        prompt,
        workdir,
        resume_session: resumeSession,
        permission_mode: permissionMode,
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
    if (Array.isArray(data.recent_workdirs)) {
      renderRecentWorkdirs(data.recent_workdirs, data.workdir || els.inputWorkdir.value.trim());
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
      if (Array.isArray(data.recent_workdirs)) {
        renderRecentWorkdirs(data.recent_workdirs, data.path);
      }
      updateStatus("done", `작업 폴더를 변경했습니다: ${data.path}`);
    } else if (data && data.cancelled) {
      updateStatus("idle", "폴더 선택을 취소했습니다.");
    } else {
      updateStatus("error", (data && data.message) || "폴더를 선택하지 못했습니다.");
    }
  }

  async function handleEnvCheck() {
    if (isShuttingDown) return;
    const workdir = encodeURIComponent(els.inputWorkdir.value.trim());
    const { ok, data } = await apiJson(`/api/env-check?workdir=${workdir}`);
    if (ok && data.ok) {
      renderEnvItems(data.env);
      updateStatus("done", "환경 점검 결과를 표시했습니다. 아래 항목을 확인한 뒤 환경 점검 닫기 버튼을 눌러 주세요.");
      if (els.envPanelTitle) {
        els.envPanelTitle.focus();
      }
    } else {
      updateStatus("error", "환경 점검을 실행하지 못했습니다.");
    }
  }

  async function handleClearLog() {
    await apiJson("/api/clear-log", { method: "POST" });
  }

  async function handleCopyLog() {
    const text = els.logOutput.value;
    if (!text) {
      announceOnce("복사할 로그 내용이 없습니다.");
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      announceOnce("응답 로그를 클립보드에 복사했습니다.");
    } catch (_err) {
      els.logOutput.focus();
      els.logOutput.select();
      document.execCommand("copy");
      announceOnce("응답 로그를 클립보드에 복사했습니다.");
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
      els.btnRun,
      els.btnStop,
      els.btnEnvCheck,
      els.btnPickFolder,
      els.btnShutdown,
      els.btnClearLog,
      els.inputWorkdir,
      els.selectRecentWorkdir,
      els.inputPrompt,
      els.selectPermissionMode,
      els.chkResume,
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
    // 브라우저 창을 강제로 window.close() 하지 않고 서버만 안전하게 종료합니다.
    enterShutdownState(msg);
  }

  function setupClickDelegation() {
    // 시각용 텍스트·옵션 카드 클릭 시 실제 컨트롤에 선택·포커스 위임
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

    if (els.selectRecentWorkdir) {
      els.selectRecentWorkdir.addEventListener("change", () => {
        const chosen = els.selectRecentWorkdir.value;
        if (!chosen) return;
        els.inputWorkdir.value = chosen;
        saveSettings({ workdir: chosen });
        updateStatus("done", `최근 작업 폴더로 전환했습니다: ${chosen}`);
      });
    }

    els.inputPrompt.addEventListener("keydown", (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") {
        ev.preventDefault();
        handleRun();
      }
    });

    els.btnRun.addEventListener("click", handleRun);
    els.btnStop.addEventListener("click", handleStop);
    els.btnPickFolder.addEventListener("click", handlePickFolder);
    els.btnEnvCheck.addEventListener("click", handleEnvCheck);
    els.btnEnvClose.addEventListener("click", () => {
      els.envPanel.hidden = true;
      els.btnEnvCheck.focus();
    });
    els.btnClearLog.addEventListener("click", handleClearLog);
    els.btnCopyLog.addEventListener("click", handleCopyLog);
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
