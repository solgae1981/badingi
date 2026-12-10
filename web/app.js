(() => {
  "use strict";

  const MODE_HELP = {
    gemini: "작업 폴더에서 안티그래비티(agy) 양방향 대화 채널(또는 제미나이 CLI)로 요청하고, 질문·보고와 선택 응답을 주고받습니다.",
    shell: "윈도우 파워쉘(맥 테스트 시 터미널 쉘)에서 명령어를 직접 실행합니다. 한글 UTF-8 출력과 실행 정책 우회가 자동 적용됩니다.",
    demo: "외부 도구 없이 대화/상세 로그 분리, 첨부 전달, 오류 완충, 자동점검, 권한 승인·선택 응답을 체험합니다. 키워드: 자동점검, 승인, 선택, 정책, 인코딩, 경로, 긴작업",
  };

  const MODE_PLACEHOLDER = {
    gemini: "예: 현재 폴더의 개발노트를 확인해 줘 (Ctrl+Enter 또는 Cmd+Enter로 전송)",
    shell: "예: python --version 또는 Get-ChildItem (Ctrl+Enter 또는 Cmd+Enter로 실행)",
    demo: "아무 문장이나 '자동점검', '승인', '선택', '정책', '인코딩', '경로', '긴작업'을 입력해 보세요.",
  };

  const els = {
    btnSettingsToggle: document.getElementById("btn-settings-toggle"),
    btnSettingsClose: document.getElementById("btn-settings-close"),
    settingsPanel: document.getElementById("settings-panel"),
    settingsPanelTitle: document.getElementById("settings-panel-title"),
    btnResetSession: document.getElementById("btn-reset-session"),
    btnEnvCheck: document.getElementById("btn-env-check"),
    btnEnvRefresh: document.getElementById("btn-env-refresh"),
    btnEnvClose: document.getElementById("btn-env-close"),
    envPanel: document.getElementById("env-panel"),
    envPanelTitle: document.getElementById("env-panel-title"),
    envSummary: document.getElementById("env-summary"),
    envList: document.getElementById("env-list"),
    setupProgressWrap: document.getElementById("setup-progress-wrap"),
    setupStatusMessage: document.getElementById("setup-status-message"),
    setupLogOutput: document.getElementById("setup-log-output"),
    btnSetupStop: document.getElementById("btn-setup-stop"),
    btnUpdateCheck: document.getElementById("btn-update-check"),
    updatePanel: document.getElementById("update-panel"),
    updatePanelTitle: document.getElementById("update-panel-title"),
    updateStatusMessage: document.getElementById("update-status-message"),
    updateDetail: document.getElementById("update-detail"),
    btnUpdateApply: document.getElementById("btn-update-apply"),
    btnUpdateClose: document.getElementById("btn-update-close"),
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
    btnPermissionMode: document.getElementById("btn-permission-mode"),
    permissionModePanel: document.getElementById("permission-mode-panel"),
    chkAutoVerify: document.getElementById("chk-auto-verify"),
    btnAutoVerifyRetries: document.getElementById("btn-auto-verify-retries"),
    autoVerifyRetriesPanel: document.getElementById("auto-verify-retries-panel"),
    chkAnnounce: document.getElementById("chk-announce"),
    chkSound: document.getElementById("chk-sound"),
    btnOpenSounds: document.getElementById("btn-open-sounds"),
    inputPrompt: document.getElementById("input-prompt"),
    btnRun: document.getElementById("btn-run"),
    btnStop: document.getElementById("btn-stop"),
    statusMessage: document.getElementById("status-message"),
    statusElapsed: document.getElementById("status-elapsed"),
    statusProgressNote: document.getElementById("status-progress-note"),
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
    btnHistoryToggle: document.getElementById("btn-history-toggle"),
    chatHistoryPanel: document.getElementById("chat-history-panel"),
    chatHistoryTitle: document.getElementById("chat-history-title"),
    btnCopyHistory: document.getElementById("btn-copy-history"),
    chatHistoryOutput: document.getElementById("chat-history-output"),
    btnHistoryClose: document.getElementById("btn-history-close"),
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

  const WORKING_SOUND_INTERVAL_MS = 3000;
  const PROGRESS_CHECKIN_SEC = 30;
  const STALL_WARN_FIRST_SEC = 60;
  const STALL_WARN_REPEAT_SEC = 60;

  let eventSource = null;
  let heartbeatTimer = null;
  let workingSoundTimer = null;
  let progressTimer = null;
  let taskStartedAt = 0;
  let lastActivityAt = 0;
  let lastMilestoneSec = 0;
  let lastStallAlertSec = 0;
  let audioCtx = null;
  let activeSoundAudio = null;
  let activeSoundKind = null;
  let soundSelection = { working: "", waiting: "", error: "", completed: "" };
  let soundVolume = 80;
  let isRunning = false;
  let lastRunnerState = "idle";
  let isSetupRunning = false;
  let lastSetupState = "idle";
  let isUpdating = false;
  let lastUpdateState = "idle";
  let latestEnvData = null;
  let isShuttingDown = false;
  let announceBuffer = [];
  let announceTimer = null;
  let closingSent = false;
  let attachments = [];
  let activeInteraction = null;
  let chatTurns = [];
  let isHistoryOpen = false;
  const disclosurePickers = [];
  let permissionPicker = null;
  let autoVerifyRetriesPicker = null;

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

  function scheduleToneSequence(ctx, notes) {
    let startAt = ctx.currentTime + 0.015;
    for (const note of notes) {
      const vol = note.gain || 0.38;
      const dur = note.duration || 0.11;
      const attack = Math.min(0.014, dur * 0.25);
      const sustainEnd = Math.max(startAt + attack + 0.008, startAt + dur * 0.65);

      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = note.type || "triangle";
      osc.frequency.setValueAtTime(note.freq, startAt);

      gain.gain.setValueAtTime(0.0001, startAt);
      gain.gain.linearRampToValueAtTime(vol, startAt + attack);
      gain.gain.linearRampToValueAtTime(vol * 0.85, sustainEnd);
      gain.gain.exponentialRampToValueAtTime(0.0001, startAt + dur);

      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(startAt);
      osc.stop(startAt + dur + 0.02);

      // 소형 스피커·스크린리더 환경에서도 또렷하게 들리도록 은은한 2배음 보강
      const overtoneVol = note.overtoneGain !== undefined ? note.overtoneGain : vol * 0.22;
      if (overtoneVol > 0.001) {
        const overtone = ctx.createOscillator();
        const overtoneGain = ctx.createGain();
        overtone.type = "sine";
        overtone.frequency.setValueAtTime(note.freq * 2, startAt);

        overtoneGain.gain.setValueAtTime(0.0001, startAt);
        overtoneGain.gain.linearRampToValueAtTime(overtoneVol, startAt + attack);
        overtoneGain.gain.linearRampToValueAtTime(overtoneVol * 0.75, sustainEnd);
        overtoneGain.gain.exponentialRampToValueAtTime(0.0001, startAt + dur);

        overtone.connect(overtoneGain);
        overtoneGain.connect(ctx.destination);
        overtone.start(startAt);
        overtone.stop(startAt + dur + 0.02);
      }

      startAt += dur + (note.gap || 0.035);
    }
  }

  function playToneSequence(notes) {
    if (!els.chkSound || !els.chkSound.checked) return;
    try {
      const ctx = getAudioContext();
      if (!ctx) return;
      if (ctx.state === "suspended") {
        ctx.resume()
          .then(() => {
            if (els.chkSound && els.chkSound.checked) {
              scheduleToneSequence(ctx, notes);
            }
          })
          .catch(() => {});
        return;
      }
      scheduleToneSequence(ctx, notes);
    } catch (_err) {
      // 오디오 장치가 없거나 브라우저 정책으로 재생 불가한 경우 조용히 무시
    }
  }

  function stopWorkingSoundLoop() {
    if (workingSoundTimer !== null) {
      window.clearInterval(workingSoundTimer);
      workingSoundTimer = null;
    }
  }

  function startWorkingSoundLoop() {
    if (workingSoundTimer !== null) return;
    if (isShuttingDown || !els.chkSound || !els.chkSound.checked) return;
    workingSoundTimer = window.setInterval(() => {
      if (
        isShuttingDown ||
        lastRunnerState !== "running" ||
        !els.chkSound ||
        !els.chkSound.checked
      ) {
        stopWorkingSoundLoop();
        return;
      }
      playStatusSound("working");
    }, WORKING_SOUND_INTERVAL_MS);
  }

  function stopActiveSoundAudio() {
    if (activeSoundAudio) {
      try {
        activeSoundAudio.pause();
        activeSoundAudio.currentTime = 0;
      } catch (_err) {
        // ignore
      }
      activeSoundAudio = null;
      activeSoundKind = null;
    }
  }

  function applySoundSettings(cfg) {
    if (!cfg || typeof cfg !== "object") return;
    if (typeof cfg.sound_enabled === "boolean" && els.chkSound) {
      els.chkSound.checked = cfg.sound_enabled;
      if (!cfg.sound_enabled) {
        stopWorkingSoundLoop();
        stopActiveSoundAudio();
      } else if (lastRunnerState === "running") {
        startWorkingSoundLoop();
      }
    }
    if (typeof cfg.sound_volume === "number" && !Number.isNaN(cfg.sound_volume)) {
      soundVolume = Math.max(0, Math.min(100, Math.round(cfg.sound_volume)));
      if (activeSoundAudio) {
        activeSoundAudio.volume = soundVolume / 100;
      }
    }
    if (cfg.sound_selection && typeof cfg.sound_selection === "object") {
      soundSelection = {
        working: typeof cfg.sound_selection.working === "string" ? cfg.sound_selection.working : "",
        waiting: typeof cfg.sound_selection.waiting === "string" ? cfg.sound_selection.waiting : "",
        error: typeof cfg.sound_selection.error === "string" ? cfg.sound_selection.error : "",
        completed: typeof cfg.sound_selection.completed === "string" ? cfg.sound_selection.completed : "",
      };
    }
  }

  function mapKindToSelectionKey(kind) {
    if (kind === "working" || kind === "start") return "working";
    if (kind === "attention") return "waiting";
    if (kind === "error") return "error";
    if (kind === "done") return "completed";
    return "";
  }

  function playBuiltinStatusSound(kind) {
    if (kind === "start") {
      playToneSequence([
        { freq: 523.25, duration: 0.09, gain: 0.40, type: "triangle" },
        { freq: 659.25, duration: 0.13, gain: 0.42, type: "triangle" },
      ]);
    } else if (kind === "working") {
      playToneSequence([
        { freq: 587.33, duration: 0.075, gain: 0.30, type: "triangle", gap: 0.045 },
        { freq: 739.99, duration: 0.085, gain: 0.30, type: "triangle" },
      ]);
    } else if (kind === "done") {
      playToneSequence([
        { freq: 523.25, duration: 0.09, gain: 0.42, type: "triangle" },
        { freq: 659.25, duration: 0.09, gain: 0.42, type: "triangle" },
        { freq: 783.99, duration: 0.22, gain: 0.45, type: "triangle" },
      ]);
    } else if (kind === "stopped") {
      playToneSequence([
        { freq: 493.88, duration: 0.11, gain: 0.40, type: "triangle" },
        { freq: 392.00, duration: 0.16, gain: 0.40, type: "triangle" },
      ]);
    } else if (kind === "error") {
      playToneSequence([
        { freq: 311.13, duration: 0.14, gain: 0.44, type: "triangle", gap: 0.05 },
        { freq: 233.08, duration: 0.22, gain: 0.44, type: "triangle" },
      ]);
    } else if (kind === "attention") {
      playToneSequence([
        { freq: 659.25, duration: 0.11, gain: 0.44, type: "triangle", gap: 0.05 },
        { freq: 880.0, duration: 0.20, gain: 0.44, type: "triangle" },
      ]);
    } else if (kind === "toggle") {
      playToneSequence([
        { freq: 659.25, duration: 0.09, gain: 0.38, type: "triangle" },
        { freq: 783.99, duration: 0.12, gain: 0.38, type: "triangle" },
      ]);
    }
  }

  function playStatusSound(kind) {
    if (!els.chkSound || !els.chkSound.checked) return;

    const selKey = mapKindToSelectionKey(kind);
    const selectedFile = selKey ? soundSelection[selKey] : "";
    if (!selectedFile) {
      if (kind !== "working") {
        stopActiveSoundAudio();
      }
      playBuiltinStatusSound(kind);
      return;
    }

    // 작업중 반복음이 아직 재생 중이면 겹치지 않게 대기
    if (kind === "working" && activeSoundAudio && !activeSoundAudio.paused && activeSoundKind === "working") {
      return;
    }

    stopActiveSoundAudio();

    try {
      const audio = new Audio(`/api/sounds/file/${encodeURIComponent(selectedFile)}`);
      audio.volume = Math.max(0, Math.min(1, soundVolume / 100));
      activeSoundAudio = audio;
      activeSoundKind = kind;

      audio.addEventListener("ended", () => {
        if (activeSoundAudio === audio) {
          activeSoundAudio = null;
          activeSoundKind = null;
        }
      });
      audio.addEventListener("error", () => {
        if (activeSoundAudio === audio) {
          activeSoundAudio = null;
          activeSoundKind = null;
          playBuiltinStatusSound(kind);
        }
      });

      const playPromise = audio.play();
      if (playPromise && typeof playPromise.catch === "function") {
        playPromise.catch(() => {
          if (activeSoundAudio === audio) {
            activeSoundAudio = null;
            activeSoundKind = null;
          }
          playBuiltinStatusSound(kind);
        });
      }
    } catch (_err) {
      playBuiltinStatusSound(kind);
    }
  }

  function normalizePermissionValue(raw) {
    if (raw === "default" || raw === "plan") return "default";
    if (raw === "auto_all") return "auto_all";
    return "auto";
  }

  function normalizeAutoVerifyRetries(raw) {
    const n = parseInt(raw, 10);
    if (Number.isNaN(n)) return 2;
    return Math.max(1, Math.min(5, n));
  }

  function closeAllPickers(exceptPicker, shouldFocus) {
    for (const picker of disclosurePickers) {
      if (picker && picker !== exceptPicker && picker.isOpen()) {
        picker.setOpen(false, Boolean(shouldFocus));
      }
    }
  }

  function createDisclosurePicker(config) {
    const trigger = config.trigger;
    const panel = config.panel;
    const prefixLabel = config.prefixLabel;
    const onSelect = config.onSelect;
    if (!trigger || !panel) return null;

    const options = Array.from(panel.querySelectorAll(".picker-option"));
    let currentValue = String(config.initialValue || "");

    function findOption(val) {
      return options.find((btn) => btn.getAttribute("data-value") === String(val)) || options[0] || null;
    }

    function setValue(val) {
      const matched = findOption(val);
      if (!matched) return;
      currentValue = String(matched.getAttribute("data-value") || "");
      const shortLabel = matched.getAttribute("data-short-label") || matched.textContent.trim();
      trigger.textContent = `${prefixLabel}: ${shortLabel}`;
      for (const btn of options) {
        const selected = btn === matched;
        btn.classList.toggle("is-selected", selected);
        btn.setAttribute("aria-pressed", selected ? "true" : "false");
      }
    }

    function isOpen() {
      return !panel.hidden;
    }

    function setOpen(open, shouldFocus) {
      const willOpen = Boolean(open) && !trigger.disabled;
      if (willOpen) {
        closeAllPickers(api, false);
      }
      panel.hidden = !willOpen;
      trigger.setAttribute("aria-expanded", willOpen ? "true" : "false");
      if (willOpen && shouldFocus) {
        const activeBtn = findOption(currentValue);
        if (activeBtn) activeBtn.focus();
      } else if (!willOpen && shouldFocus) {
        trigger.focus();
      }
    }

    function setDisabled(disabled) {
      const flag = Boolean(disabled);
      trigger.disabled = flag;
      for (const btn of options) {
        btn.disabled = flag;
      }
      if (flag && isOpen()) {
        setOpen(false, false);
      }
    }

    trigger.addEventListener("click", () => {
      setOpen(!isOpen(), true);
    });

    trigger.addEventListener("keydown", (ev) => {
      if (ev.key === "ArrowDown" && !isOpen()) {
        ev.preventDefault();
        setOpen(true, true);
      } else if (ev.key === "Escape" && isOpen()) {
        ev.preventDefault();
        setOpen(false, true);
      }
    });

    panel.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        ev.preventDefault();
        setOpen(false, true);
        return;
      }
      const idx = options.indexOf(document.activeElement);
      if (idx === -1) return;
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        options[(idx + 1) % options.length].focus();
      } else if (ev.key === "ArrowUp") {
        ev.preventDefault();
        options[(idx - 1 + options.length) % options.length].focus();
      } else if (ev.key === "Home") {
        ev.preventDefault();
        options[0].focus();
      } else if (ev.key === "End") {
        ev.preventDefault();
        options[options.length - 1].focus();
      }
    });

    for (const btn of options) {
      btn.addEventListener("click", () => {
        const nextVal = String(btn.getAttribute("data-value") || "");
        const shortLabel = btn.getAttribute("data-short-label") || btn.textContent.trim();
        setValue(nextVal);
        setOpen(false, true);
        if (typeof onSelect === "function") {
          onSelect(nextVal, shortLabel);
        }
      });
    }

    const api = {
      getValue: () => currentValue,
      setValue,
      isOpen,
      setOpen,
      setDisabled,
      contains: (node) => trigger.contains(node) || panel.contains(node),
    };

    setValue(currentValue);
    disclosurePickers.push(api);
    return api;
  }

  function syncAutoVerifyControls() {
    if (!autoVerifyRetriesPicker || !els.chkAutoVerify) return;
    autoVerifyRetriesPicker.setDisabled(isShuttingDown || !els.chkAutoVerify.checked);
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
    if (valid !== "gemini") {
      closeAllPickers(null, false);
    }
    els.btnRun.textContent = valid === "shell" ? "실행" : "전송";
  }

  function setSettingsOpen(open, shouldFocus) {
    if (!open) {
      closeAllPickers(null, false);
    }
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

  function getHistoryCount() {
    return Math.max(0, chatTurns.length - 1);
  }

  function updateHistoryToggleLabel() {
    if (!els.btnHistoryToggle) return;
    const count = getHistoryCount();
    const baseLabel = isHistoryOpen ? "지난 대화 접기" : "지난 대화 보기";
    els.btnHistoryToggle.textContent = count > 0 ? `${baseLabel} (${count}건)` : baseLabel;
  }

  function setHistoryOpen(open, shouldFocus) {
    if (!els.chatHistoryPanel || !els.btnHistoryToggle) return;
    isHistoryOpen = Boolean(open);
    els.chatHistoryPanel.hidden = !isHistoryOpen;
    els.btnHistoryToggle.setAttribute("aria-expanded", isHistoryOpen ? "true" : "false");
    updateHistoryToggleLabel();
    if (isHistoryOpen && shouldFocus && els.chatHistoryTitle) {
      els.chatHistoryTitle.focus();
    } else if (!isHistoryOpen && shouldFocus && els.btnHistoryToggle) {
      els.btnHistoryToggle.focus();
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

  function formatElapsedKorean(totalSeconds) {
    const sec = Math.max(0, Math.floor(totalSeconds));
    if (sec < 60) {
      return `경과 ${sec}초`;
    }
    const mins = Math.floor(sec / 60);
    const rem = sec % 60;
    return rem > 0 ? `경과 ${mins}분 ${rem}초` : `경과 ${mins}분`;
  }

  function markTaskActivity() {
    lastActivityAt = Date.now();
    lastStallAlertSec = 0;
    if (els.statusProgressNote && els.statusProgressNote.classList.contains("is-warning")) {
      els.statusProgressNote.textContent = "";
      els.statusProgressNote.classList.remove("is-warning");
      els.statusProgressNote.hidden = true;
    }
  }

  function stopProgressMonitor() {
    if (progressTimer) {
      window.clearInterval(progressTimer);
      progressTimer = null;
    }
    taskStartedAt = 0;
    lastActivityAt = 0;
    lastMilestoneSec = 0;
    lastStallAlertSec = 0;
    if (els.statusElapsed) {
      els.statusElapsed.textContent = "";
      els.statusElapsed.hidden = true;
    }
    if (els.statusProgressNote) {
      els.statusProgressNote.textContent = "";
      els.statusProgressNote.classList.remove("is-warning");
      els.statusProgressNote.hidden = true;
    }
  }

  function startProgressMonitor() {
    const now = Date.now();
    if (!taskStartedAt) {
      taskStartedAt = now;
      lastMilestoneSec = 0;
      lastStallAlertSec = 0;
    }
    if (!lastActivityAt) {
      lastActivityAt = now;
    }
    if (els.statusElapsed) {
      els.statusElapsed.textContent = formatElapsedKorean((now - taskStartedAt) / 1000);
      els.statusElapsed.hidden = false;
    }
    if (progressTimer) return;
    progressTimer = window.setInterval(() => {
      if (isShuttingDown || !(isRunning || isSetupRunning || isUpdating)) {
        stopProgressMonitor();
        return;
      }
      const cur = Date.now();
      const elapsedSec = Math.floor((cur - taskStartedAt) / 1000);
      const silentSec = Math.floor((cur - lastActivityAt) / 1000);
      if (els.statusElapsed) {
        els.statusElapsed.textContent = formatElapsedKorean(elapsedSec);
        els.statusElapsed.hidden = false;
      }

      if (lastRunnerState === "waiting_input") {
        return;
      }

      if (silentSec >= STALL_WARN_FIRST_SEC) {
        const warnText =
          `${silentSec}초 동안 새 출력이 없습니다. 별도 로그인 창이 열려 있거나 입력 대기 중일 수 있으니 확인하거나 '실행 중단' 버튼을 눌러 주세요.`;
        if (els.statusProgressNote) {
          els.statusProgressNote.textContent = warnText;
          els.statusProgressNote.classList.add("is-warning");
          els.statusProgressNote.hidden = false;
        }
        if (lastStallAlertSec === 0 || (silentSec - lastStallAlertSec) >= STALL_WARN_REPEAT_SEC) {
          lastStallAlertSec = silentSec;
          playStatusSound("attention");
          announceOnce(warnText);
        }
      } else if (
        elapsedSec >= PROGRESS_CHECKIN_SEC &&
        (elapsedSec - lastMilestoneSec) >= PROGRESS_CHECKIN_SEC
      ) {
        lastMilestoneSec = elapsedSec;
        announceOnce(`작업이 계속 진행 중입니다. ${formatElapsedKorean(elapsedSec)}.`);
      }
    }, 1000);
  }

  function syncProgressMonitor() {
    if (isRunning || isSetupRunning || isUpdating) {
      startProgressMonitor();
    } else {
      stopProgressMonitor();
    }
  }

  function updateStatus(state, message) {
    isRunning = state === "running" || state === "waiting_input";
    if (state !== "running" && !isSetupRunning && !isUpdating) {
      stopWorkingSoundLoop();
    }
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
    els.btnRun.disabled = isRunning || isSetupRunning || isUpdating || isShuttingDown;
    els.btnStop.disabled = !isRunning;
    if (els.btnResetSession) {
      els.btnResetSession.disabled = isRunning || isSetupRunning || isUpdating || isShuttingDown;
    }
    syncSetupActionButtons();
    syncUpdateButtons();
    syncProgressMonitor();
  }

  function syncSetupActionButtons() {
    if (!els.envList) return;
    els.envList.querySelectorAll(".env-action-btn").forEach((btn) => {
      const canAuto = btn.dataset.canAutoRun === "1";
      btn.disabled = !canAuto || isSetupRunning || isRunning || isUpdating || isShuttingDown;
    });
    if (els.btnSetupStop) {
      els.btnSetupStop.disabled = !isSetupRunning || isShuttingDown;
    }
    if (els.btnEnvRefresh) {
      els.btnEnvRefresh.disabled = isSetupRunning || isUpdating || isShuttingDown;
    }
  }

  function syncUpdateButtons() {
    if (els.btnUpdateCheck) {
      els.btnUpdateCheck.disabled = isUpdating || isShuttingDown;
    }
    if (els.btnUpdateApply) {
      els.btnUpdateApply.disabled = isUpdating || isRunning || isSetupRunning || isShuttingDown;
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
      els.interactionTitle.textContent = "사용자 판단 요청";
      els.interactionSummary.textContent = "";
      els.interactionDetail.textContent = "";
      els.interactionDetail.hidden = true;
      els.interactionActions.innerHTML = "";
      return;
    }

    els.interactionTitle.textContent = interaction.title || "사용자 판단 요청";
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

  const CHAT_EMPTY_TEXT = "가장 최근 작업에 대한 답변이 여기에 표시됩니다.";
  const CHAT_WAITING_TEXT = "답변을 기다리고 있습니다.";
  const HISTORY_EMPTY_TEXT = "아직 쌓인 지난 대화가 없습니다.";

  function setRegionPlaceholder(containerEl, text) {
    if (!containerEl) return;
    containerEl.innerHTML = "";
    const p = document.createElement("p");
    p.className = "chat-placeholder";
    p.textContent = text;
    containerEl.appendChild(p);
  }

  function removeRegionPlaceholder(containerEl) {
    if (!containerEl) return;
    const ph = containerEl.querySelector(".chat-placeholder");
    if (ph) {
      ph.remove();
    }
  }

  function createChatLineElement(text, stream) {
    const p = document.createElement("p");
    p.className = "chat-line";
    if (stream === "user") {
      p.classList.add("chat-line-user");
    } else if (stream === "stderr") {
      p.classList.add("chat-line-error");
    }
    p.textContent = text;
    return p;
  }

  function appendChatLinesToContainer(containerEl, text, stream) {
    if (!containerEl || !text) return;
    const lines = String(text).split(/\r?\n/).filter((part) => part.length > 0);
    if (lines.length === 0) return;
    removeRegionPlaceholder(containerEl);
    for (const part of lines) {
      containerEl.appendChild(createChatLineElement(part, stream));
    }
    containerEl.scrollTop = containerEl.scrollHeight;
  }

  function formatTurnText(turn) {
    if (!turn) return "";
    const parts = [];
    if (turn.userLine) {
      parts.push(turn.userLine);
    }
    if (Array.isArray(turn.replyLines) && turn.replyLines.length > 0) {
      parts.push(turn.replyLines.map((item) => item.text).join("\n"));
    }
    return parts.join("\n");
  }

  function getLatestChatText() {
    if (chatTurns.length === 0) return "";
    const latest = chatTurns[chatTurns.length - 1];
    if (!latest || !Array.isArray(latest.replyLines) || latest.replyLines.length === 0) {
      return "";
    }
    return latest.replyLines.map((item) => item.text).join("\n");
  }

  function getHistoryChatText() {
    if (chatTurns.length <= 1) return "";
    return chatTurns
      .slice(0, -1)
      .map(formatTurnText)
      .filter(Boolean)
      .join("\n\n");
  }

  function appendTurnToHistory(turn) {
    if (!els.chatHistoryOutput || !turn) return;
    const hasUser = Boolean(turn.userLine);
    const hasReply = Array.isArray(turn.replyLines) && turn.replyLines.length > 0;
    if (!hasUser && !hasReply) return;

    removeRegionPlaceholder(els.chatHistoryOutput);
    const turnEl = document.createElement("div");
    turnEl.className = "history-turn";

    if (hasUser) {
      const userParts = String(turn.userLine).split(/\r?\n/).filter((part) => part.length > 0);
      for (const part of userParts) {
        turnEl.appendChild(createChatLineElement(part, "user"));
      }
    }

    if (hasReply) {
      for (const item of turn.replyLines) {
        const replyParts = String(item.text).split(/\r?\n/).filter((part) => part.length > 0);
        for (const part of replyParts) {
          turnEl.appendChild(createChatLineElement(part, item.stream));
        }
      }
    }

    els.chatHistoryOutput.appendChild(turnEl);
    els.chatHistoryOutput.scrollTop = els.chatHistoryOutput.scrollHeight;
  }

  function resetChatDisplay() {
    chatTurns = [];
    setRegionPlaceholder(els.chatOutput, CHAT_EMPTY_TEXT);
    setRegionPlaceholder(els.chatHistoryOutput, HISTORY_EMPTY_TEXT);
    updateHistoryToggleLabel();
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
      if (entry.stream === "user") {
        if (chatTurns.length > 0) {
          appendTurnToHistory(chatTurns[chatTurns.length - 1]);
        }
        chatTurns.push({ userLine: chatLine, replyLines: [] });
        setRegionPlaceholder(els.chatOutput, CHAT_WAITING_TEXT);
        updateHistoryToggleLabel();
      } else {
        if (chatTurns.length === 0) {
          chatTurns.push({ userLine: "", replyLines: [] });
        }
        const streamKind = entry.stream || "assistant";
        chatTurns[chatTurns.length - 1].replyLines.push({ text: chatLine, stream: streamKind });
        appendChatLinesToContainer(els.chatOutput, chatLine, streamKind);
      }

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
    latestEnvData = envData || null;
    if (els.envSummary) {
      els.envSummary.textContent = (envData && envData.summary) || "";
      els.envSummary.hidden = !els.envSummary.textContent;
    }
    els.envList.innerHTML = "";
    const items = (envData && Array.isArray(envData.items)) ? envData.items : [];
    for (const item of items) {
      const li = document.createElement("li");
      li.className = "env-item";
      if (item.level === "warning") {
        li.classList.add("env-item-warning");
      } else if (item.level === "error") {
        li.classList.add("env-item-error");
      }

      const mainText = document.createElement("div");
      mainText.className = "env-item-main";
      mainText.textContent = `${item.name} (${item.status}): ${item.detail}`;
      li.appendChild(mainText);

      if (item.action_id) {
        if (item.action_notice) {
          const notice = document.createElement("p");
          notice.className = "env-item-notice";
          notice.textContent = item.action_notice;
          li.appendChild(notice);
        }
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-small btn-primary env-action-btn";
        btn.textContent = item.action_label || "설치·설정 실행";
        btn.dataset.actionId = item.action_id;
        btn.dataset.canAutoRun = item.can_auto_run ? "1" : "0";
        btn.disabled = !item.can_auto_run || isSetupRunning || isRunning || isShuttingDown;
        btn.addEventListener("click", () => {
          handleSetupRun(item.action_id, item.action_label || item.name, item.action_notice || "");
        });
        li.appendChild(btn);
      }

      els.envList.appendChild(li);
    }
    els.envPanel.hidden = false;
    syncSetupActionButtons();
  }

  function renderSetupState(setupData, shouldAnnounce) {
    if (!setupData || !els.setupProgressWrap) return;
    const nextState = setupData.state || "idle";
    const prevState = lastSetupState;
    lastSetupState = nextState;
    isSetupRunning = nextState === "running";

    const hasLogs = els.setupLogOutput && els.setupLogOutput.value.trim().length > 0;
    const shouldShow = isSetupRunning || nextState !== "idle" || hasLogs;
    els.setupProgressWrap.hidden = !shouldShow;

    if (els.setupStatusMessage) {
      els.setupStatusMessage.textContent = setupData.message || "";
      els.setupStatusMessage.classList.remove("is-running", "is-error", "is-done");
      if (nextState === "running") {
        els.setupStatusMessage.classList.add("is-running");
      } else if (nextState === "error") {
        els.setupStatusMessage.classList.add("is-error");
      } else if (nextState === "done") {
        els.setupStatusMessage.classList.add("is-done");
      }
    }

    if (els.btnRun) {
      els.btnRun.disabled = isRunning || isSetupRunning || isShuttingDown;
    }
    if (els.btnResetSession) {
      els.btnResetSession.disabled = isRunning || isSetupRunning || isShuttingDown;
    }
    syncSetupActionButtons();
    syncProgressMonitor();

    if (nextState === "running") {
      if (prevState !== "running") {
        playStatusSound("start");
      }
      startWorkingSoundLoop();
    } else {
      if (!isRunning) {
        stopWorkingSoundLoop();
      }
      if (shouldAnnounce && prevState === "running") {
        if (nextState === "done") {
          playStatusSound("done");
        } else if (nextState === "stopped") {
          playStatusSound("stopped");
        } else if (nextState === "error") {
          playStatusSound("error");
        }
      }
    }

    if (shouldAnnounce && setupData.message && nextState !== prevState) {
      announceOnce(setupData.message);
    }
  }

  function renderUpdateState(updateData, shouldAnnounce) {
    if (!updateData || !els.updatePanel) return;
    const nextState = updateData.state || "idle";
    const prevState = lastUpdateState;
    lastUpdateState = nextState;
    isUpdating = nextState === "checking" || nextState === "updating";

    if (els.updateStatusMessage && updateData.message) {
      els.updateStatusMessage.textContent = updateData.message;
      els.updateStatusMessage.classList.remove("is-error", "is-done");
      if (nextState === "error") {
        els.updateStatusMessage.classList.add("is-error");
      } else if (nextState === "done") {
        els.updateStatusMessage.classList.add("is-done");
      }
    }

    const lastCheck = updateData.last_check || null;
    if (els.updateDetail) {
      const parts = [];
      if (updateData.local_version) {
        parts.push(`현재 버전: ${updateData.local_version}${updateData.local_sha ? ` (${updateData.local_sha})` : ""}`);
      }
      if (lastCheck && lastCheck.ok) {
        if (lastCheck.remote_version) {
          parts.push(`깃허브 최신: ${lastCheck.remote_version}${lastCheck.remote_sha ? ` (${lastCheck.remote_sha})` : ""}`);
        }
        if (lastCheck.commit_title) {
          parts.push(`최근 변경: ${lastCheck.commit_title}`);
        }
      }
      els.updateDetail.textContent = parts.join(" · ");
      els.updateDetail.hidden = !els.updateDetail.textContent;
    }

    if (els.btnUpdateApply) {
      const canApply = Boolean(lastCheck && lastCheck.ok && lastCheck.update_available && !updateData.restart_required);
      els.btnUpdateApply.hidden = !canApply;
    }

    if (els.btnRun) {
      els.btnRun.disabled = isRunning || isSetupRunning || isUpdating || isShuttingDown;
    }
    if (els.btnResetSession) {
      els.btnResetSession.disabled = isRunning || isSetupRunning || isUpdating || isShuttingDown;
    }
    syncSetupActionButtons();
    syncUpdateButtons();
    syncProgressMonitor();

    if (isUpdating) {
      if (prevState !== "updating" && prevState !== "checking") {
        playStatusSound("start");
      }
      startWorkingSoundLoop();
    } else {
      if (!isRunning && !isSetupRunning) {
        stopWorkingSoundLoop();
      }
      if (shouldAnnounce && (prevState === "updating" || prevState === "checking")) {
        if (nextState === "done") {
          playStatusSound("done");
        } else if (nextState === "error") {
          playStatusSound("error");
        }
      }
    }

    if (shouldAnnounce && updateData.message && nextState !== prevState) {
      announceOnce(updateData.message);
    }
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
      const setupSnap = data.setup || null;
      const updateSnap = data.update || null;

      els.inputWorkdir.value = cfg.workdir || "";
      els.chkResume.checked = cfg.resume_session !== false;
      if (permissionPicker) {
        permissionPicker.setValue(normalizePermissionValue(cfg.permission_mode));
      }
      if (els.chkAutoVerify) {
        els.chkAutoVerify.checked = cfg.auto_verify_enabled !== false;
      }
      if (autoVerifyRetriesPicker) {
        autoVerifyRetriesPicker.setValue(String(normalizeAutoVerifyRetries(cfg.auto_verify_max_retries)));
      }
      syncAutoVerifyControls();
      els.chkAnnounce.checked = cfg.announce_lines !== false;
      if (els.chkSound) {
        els.chkSound.checked = cfg.sound_enabled !== false;
      }
      applySoundSettings(cfg);

      setSelectedMode(cfg.mode || (env.gemini_available ? "gemini" : "demo"));

      resetChatDisplay();
      els.detailLogOutput.value = "";
      const logs = Array.isArray(snap.logs) ? snap.logs : [];
      for (const entry of logs) {
        appendLogEntry(entry, false);
      }
      renderErrorGuide(snap.error_guide || null);
      renderInteraction(snap.pending_interaction || null, false);
      lastRunnerState = snap.state || "idle";
      updateStatus(lastRunnerState, snap.status_message || "대기 중입니다.");
      if (lastRunnerState === "running") {
        startWorkingSoundLoop();
      } else {
        stopWorkingSoundLoop();
      }
      if (setupSnap && els.setupLogOutput) {
        els.setupLogOutput.value = "";
        const sLogs = Array.isArray(setupSnap.logs) ? setupSnap.logs : [];
        for (const sEntry of sLogs) {
          if (sEntry && sEntry.text) {
            appendTextareaLine(els.setupLogOutput, formatDetailLine(sEntry));
          }
        }
        renderSetupState(setupSnap, false);
        if (setupSnap.state === "running") {
          setSettingsOpen(true, false);
          renderEnvItems(env);
        }
      }
      if (updateSnap) {
        renderUpdateState(updateSnap, false);
        if (updateSnap.is_running || updateSnap.restart_required) {
          setSettingsOpen(true, false);
          if (els.updatePanel) {
            els.updatePanel.hidden = false;
          }
        }
      }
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
        if (
          msg.type === "line" ||
          msg.type === "status" ||
          msg.type === "interaction" ||
          msg.type === "setup_line" ||
          msg.type === "setup_status" ||
          msg.type === "update_status"
        ) {
          markTaskActivity();
        }
        if (msg.type === "line") {
          appendLogEntry(msg, true);
        } else if (msg.type === "status") {
          const nextState = msg.state || "idle";
          const prevState = lastRunnerState;
          lastRunnerState = nextState;
          updateStatus(nextState, msg.status_message);
          if (nextState === "running") {
            if (prevState !== "running" && prevState !== "waiting_input") {
              playStatusSound("start");
            }
            startWorkingSoundLoop();
          } else {
            stopWorkingSoundLoop();
            if (nextState === "waiting_input" && prevState !== "waiting_input") {
              playStatusSound("attention");
            } else if (nextState === "done" && (prevState === "running" || prevState === "waiting_input")) {
              playStatusSound("done");
            } else if (nextState === "stopped" && prevState !== "stopped") {
              playStatusSound("stopped");
            } else if (nextState === "error" && prevState !== "error") {
              playStatusSound("error");
            }
          }
        } else if (msg.type === "interaction") {
          renderInteraction(msg.interaction || null, Boolean(msg.interaction));
        } else if (msg.type === "error_guide") {
          renderErrorGuide(msg.error_guide);
        } else if (msg.type === "cleared") {
          resetChatDisplay();
          setHistoryOpen(false, false);
          els.detailLogOutput.value = "";
          renderErrorGuide(null);
          updateStatus(msg.state || "idle", msg.status_message || "대화 기록을 비웠습니다.");
        } else if (msg.type === "setup_line") {
          if (els.setupProgressWrap) {
            els.setupProgressWrap.hidden = false;
          }
          if (els.setupLogOutput && msg.text) {
            appendTextareaLine(els.setupLogOutput, formatDetailLine(msg));
          }
        } else if (msg.type === "setup_status") {
          renderSetupState(msg.setup || null, true);
          if (msg.env) {
            renderEnvItems(msg.env);
          }
        } else if (msg.type === "update_status") {
          if (els.updatePanel) {
            els.updatePanel.hidden = false;
          }
          renderUpdateState(msg.update || null, true);
        } else if (msg.type === "settings_updated") {
          const updated = msg.settings || {};
          applySoundSettings(updated);
          if (permissionPicker && typeof updated.permission_mode === "string") {
            permissionPicker.setValue(normalizePermissionValue(updated.permission_mode));
          }
          if (autoVerifyRetriesPicker && updated.auto_verify_max_retries !== undefined) {
            autoVerifyRetriesPicker.setValue(String(normalizeAutoVerifyRetries(updated.auto_verify_max_retries)));
          }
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
    const permissionMode = (permissionPicker && permissionPicker.getValue()) || "auto";
    const autoVerifyEnabled = els.chkAutoVerify ? Boolean(els.chkAutoVerify.checked) : true;
    const autoVerifyMaxRetries = autoVerifyRetriesPicker
      ? normalizeAutoVerifyRetries(autoVerifyRetriesPicker.getValue())
      : 2;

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
        auto_verify_enabled: autoVerifyEnabled,
        auto_verify_max_retries: autoVerifyMaxRetries,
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

  async function handleEnvCheck(shouldFocusTitle = true) {
    if (isShuttingDown) return;
    const workdir = encodeURIComponent(els.inputWorkdir.value.trim());
    const { ok, data } = await apiJson(`/api/env-check?workdir=${workdir}`);
    if (ok && data.ok) {
      renderEnvItems(data.env);
      if (data.setup) {
        renderSetupState(data.setup, false);
      }
      const summary = (data.env && data.env.summary) || "환경 체크 결과를 표시했습니다.";
      updateStatus("done", `${summary} 아래 항목을 확인하고 필요한 설치 버튼을 누르거나 환경 체크 닫기 버튼을 눌러 주세요.`);
      if (shouldFocusTitle && els.envPanelTitle) {
        els.envPanelTitle.focus();
      } else {
        announceOnce(summary);
      }
    } else {
      updateStatus("error", "환경 체크를 실행하지 못했습니다.");
    }
  }

  async function handleSetupRun(actionId, actionLabel, actionNotice) {
    if (isSetupRunning || isRunning || isShuttingDown) return;
    if (els.chkSound && els.chkSound.checked) {
      getAudioContext();
    }
    if (els.setupLogOutput) {
      els.setupLogOutput.value = "";
    }
    if (els.setupProgressWrap) {
      els.setupProgressWrap.hidden = false;
    }
    if (els.setupStatusMessage) {
      els.setupStatusMessage.textContent = actionNotice
        ? `${actionLabel} 요청 중: ${actionNotice}`
        : `${actionLabel} 작업을 시작하는 중입니다.`;
    }
    const { ok, data } = await apiJson("/api/setup/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        action_id: actionId,
        workdir: els.inputWorkdir.value.trim(),
      }),
    });
    if (!ok || !data.ok) {
      const errMsg = (data && data.error) || "환경 설치를 시작하지 못했습니다.";
      if (els.setupStatusMessage) {
        els.setupStatusMessage.textContent = errMsg;
      }
      updateStatus("error", errMsg);
      playStatusSound("error");
      return;
    }
    announceOnce(`${actionLabel} 작업을 시작했습니다.`);
  }

  async function handleSetupStop() {
    if (!isSetupRunning || isShuttingDown) return;
    await apiJson("/api/setup/stop", { method: "POST" });
  }

  async function handleUpdateCheck() {
    if (isUpdating || isShuttingDown) return;
    if (els.updatePanel) {
      els.updatePanel.hidden = false;
    }
    if (els.updateStatusMessage) {
      els.updateStatusMessage.textContent = "깃허브에서 최신 버전을 확인하는 중입니다...";
      els.updateStatusMessage.classList.remove("is-error", "is-done");
    }
    if (els.btnUpdateApply) {
      els.btnUpdateApply.hidden = true;
    }
    const { ok, data } = await apiJson("/api/update/check");
    if (data && data.update) {
      renderUpdateState(data.update, false);
    }
    if (ok && data && data.ok) {
      const msg = data.summary || "최신 버전 확인을 마쳤습니다.";
      if (els.updateStatusMessage) {
        els.updateStatusMessage.textContent = msg;
        els.updateStatusMessage.classList.add("is-done");
      }
      updateStatus("done", msg);
      if (els.updatePanelTitle) {
        els.updatePanelTitle.focus();
      }
      announceOnce(msg);
    } else {
      const errMsg = (data && data.error) || "최신 버전을 확인하지 못했습니다.";
      if (els.updateStatusMessage) {
        els.updateStatusMessage.textContent = errMsg;
        els.updateStatusMessage.classList.add("is-error");
      }
      updateStatus("error", errMsg);
      playStatusSound("error");
      if (els.updatePanelTitle) {
        els.updatePanelTitle.focus();
      }
    }
  }

  async function handleUpdateApply() {
    if (isUpdating || isRunning || isSetupRunning || isShuttingDown) return;
    if (els.chkSound && els.chkSound.checked) {
      getAudioContext();
    }
    const { ok, data } = await apiJson("/api/update/apply", { method: "POST" });
    if (!ok || !data.ok) {
      const errMsg = (data && data.error) || "업데이트를 시작하지 못했습니다.";
      if (els.updateStatusMessage) {
        els.updateStatusMessage.textContent = errMsg;
        els.updateStatusMessage.classList.add("is-error");
      }
      updateStatus("error", errMsg);
      playStatusSound("error");
      return;
    }
    announceOnce("바딩이 최신 버전 업데이트를 시작했습니다. 개인 설정과 로그는 그대로 유지됩니다.");
  }

  async function handleClearLog() {
    await apiJson("/api/clear-log", { method: "POST" });
  }

  async function copyPlainText(text, emptyMsg, doneMsg) {
    const content = String(text || "");
    if (!content) {
      announceOnce(emptyMsg);
      return;
    }
    try {
      await navigator.clipboard.writeText(content);
      announceOnce(doneMsg);
    } catch (_err) {
      const prevFocused = document.activeElement;
      const temp = document.createElement("textarea");
      temp.value = content;
      temp.setAttribute("readonly", "");
      temp.style.position = "fixed";
      temp.style.left = "-9999px";
      temp.style.top = "0";
      document.body.appendChild(temp);
      temp.select();
      document.execCommand("copy");
      document.body.removeChild(temp);
      if (prevFocused && typeof prevFocused.focus === "function") {
        prevFocused.focus();
      }
      announceOnce(doneMsg);
    }
  }

  async function copyTextareaText(textareaEl, emptyMsg, doneMsg) {
    const text = textareaEl ? textareaEl.value : "";
    await copyPlainText(text, emptyMsg, doneMsg);
  }

  function enterShutdownState(message) {
    if (isShuttingDown) return;
    isShuttingDown = true;
    closingSent = true;
    stopProgressMonitor();
    stopWorkingSoundLoop();
    stopActiveSoundAudio();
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
      els.btnOpenSounds,
      els.btnEnvCheck,
      els.btnEnvRefresh,
      els.btnEnvClose,
      els.btnSetupStop,
      els.btnUpdateCheck,
      els.btnUpdateApply,
      els.btnUpdateClose,
      els.btnPickFolder,
      els.btnAttachToggle,
      els.btnAttachFile,
      els.btnAttachUrlToggle,
      els.btnAttachClose,
      els.btnAttachUrlAdd,
      els.inputAttachUrl,
      els.btnRun,
      els.btnStop,
      els.btnHistoryToggle,
      els.btnCopyHistory,
      els.btnHistoryClose,
      els.btnCopyChat,
      els.btnClearLog,
      els.btnDetailToggle,
      els.btnCopyDetail,
      els.btnDetailClose,
      els.btnShutdown,
      els.inputWorkdir,
      els.inputPrompt,
      els.chkAutoVerify,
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
    for (const picker of disclosurePickers) {
      if (picker) picker.setDisabled(true);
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

    els.btnHistoryToggle.addEventListener("click", () => {
      const willOpen = els.chatHistoryPanel.hidden;
      setHistoryOpen(willOpen, true);
    });
    els.btnHistoryClose.addEventListener("click", () => {
      setHistoryOpen(false, true);
    });
    els.btnCopyHistory.addEventListener("click", () => {
      copyPlainText(
        getHistoryChatText(),
        "복사할 지난 대화가 없습니다.",
        "지난 대화 내용을 클립보드에 복사했습니다."
      );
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

    permissionPicker = createDisclosurePicker({
      trigger: els.btnPermissionMode,
      panel: els.permissionModePanel,
      prefixLabel: "권한 수준",
      initialValue: "auto",
      onSelect: (value, shortLabel) => {
        saveSettings({ permission_mode: normalizePermissionValue(value) });
        announceOnce(`권한 수준을 ${shortLabel}으로 변경했습니다.`);
      },
    });

    autoVerifyRetriesPicker = createDisclosurePicker({
      trigger: els.btnAutoVerifyRetries,
      panel: els.autoVerifyRetriesPanel,
      prefixLabel: "자동 수정 최대 횟수",
      initialValue: "2",
      onSelect: (value, shortLabel) => {
        saveSettings({ auto_verify_max_retries: normalizeAutoVerifyRetries(value) });
        announceOnce(`자동 수정 최대 횟수를 ${shortLabel}로 변경했습니다.`);
      },
    });

    document.addEventListener("click", (ev) => {
      for (const picker of disclosurePickers) {
        if (picker && picker.isOpen() && !picker.contains(ev.target)) {
          picker.setOpen(false, false);
        }
      }
    });

    if (els.chkAutoVerify) {
      els.chkAutoVerify.addEventListener("change", () => {
        const enabled = Boolean(els.chkAutoVerify.checked);
        syncAutoVerifyControls();
        saveSettings({ auto_verify_enabled: enabled });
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
          if (lastRunnerState === "running") {
            startWorkingSoundLoop();
          }
        } else {
          stopWorkingSoundLoop();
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
    if (els.btnOpenSounds) {
      els.btnOpenSounds.addEventListener("click", () => {
        const win = window.open(
          "/sounds",
          "badingi-sounds",
          "popup=yes,width=880,height=780,resizable=yes,scrollbars=yes"
        );
        if (!win) {
          window.location.href = "/sounds";
        }
      });
    }
    els.btnEnvCheck.addEventListener("click", () => handleEnvCheck(true));
    if (els.btnEnvRefresh) {
      els.btnEnvRefresh.addEventListener("click", () => handleEnvCheck(false));
    }
    if (els.btnSetupStop) {
      els.btnSetupStop.addEventListener("click", handleSetupStop);
    }
    els.btnEnvClose.addEventListener("click", () => {
      els.envPanel.hidden = true;
      els.btnEnvCheck.focus();
    });
    if (els.btnUpdateCheck) {
      els.btnUpdateCheck.addEventListener("click", handleUpdateCheck);
    }
    if (els.btnUpdateApply) {
      els.btnUpdateApply.addEventListener("click", handleUpdateApply);
    }
    if (els.btnUpdateClose) {
      els.btnUpdateClose.addEventListener("click", () => {
        els.updatePanel.hidden = true;
        if (els.btnUpdateCheck) {
          els.btnUpdateCheck.focus();
        }
      });
    }
    els.btnCopyChat.addEventListener("click", () => {
      copyPlainText(
        getLatestChatText(),
        "복사할 최신 답변이 없습니다.",
        "최신 답변을 클립보드에 복사했습니다."
      );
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
      stopWorkingSoundLoop();
      stopActiveSoundAudio();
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
