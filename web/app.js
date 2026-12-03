(() => {
  "use strict";

  const MODE_HELP = {
    gemini: "작업 폴더에서 안티그래비티(agy) 또는 제미나이 CLI에게 자연어로 요청합니다.",
    shell: "윈도우 파워쉘(맥 테스트 시 터미널 쉘)에서 명령어를 직접 실행합니다. 한글 UTF-8 출력과 실행 정책 우회가 자동 적용됩니다.",
    demo: "외부 도구 없이 실시간 줄 단위 출력, 중단, 윈도우 오류 완충을 체험합니다. 키워드: 정책, 인코딩, 경로, 긴작업",
  };

  const MODE_PLACEHOLDER = {
    gemini: "예: 현재 폴더에 간단한 파이썬 구구단 프로그램을 만들어 줘 (Ctrl+Enter 또는 Cmd+Enter로 실행)",
    shell: "예: python --version 또는 Get-ChildItem (Ctrl+Enter 또는 Cmd+Enter로 실행)",
    demo: "아무 문장이나 '정책', '인코딩', '경로', '긴작업'을 입력해 보세요.",
  };

  const els = {
    btnEnvCheck: document.getElementById("btn-env-check"),
    btnEnvClose: document.getElementById("btn-env-close"),
    envPanel: document.getElementById("env-panel"),
    envList: document.getElementById("env-list"),
    btnShutdown: document.getElementById("btn-shutdown"),
    inputWorkdir: document.getElementById("input-workdir"),
    btnPickFolder: document.getElementById("btn-pick-folder"),
    modeGemini: document.getElementById("mode-gemini"),
    modeShell: document.getElementById("mode-shell"),
    modeDemo: document.getElementById("mode-demo"),
    modeHelp: document.getElementById("mode-help"),
    geminiOptions: document.getElementById("gemini-options"),
    chkResume: document.getElementById("chk-resume"),
    inputPrompt: document.getElementById("input-prompt"),
    btnRun: document.getElementById("btn-run"),
    btnStop: document.getElementById("btn-stop"),
    statusMessage: document.getElementById("status-message"),
    errorGuidePanel: document.getElementById("error-guide-panel"),
    errorGuideTitle: document.getElementById("error-guide-title"),
    errorGuideCause: document.getElementById("error-guide-cause"),
    errorGuideSolutions: document.getElementById("error-guide-solutions"),
    chkAnnounce: document.getElementById("chk-announce"),
    btnCopyLog: document.getElementById("btn-copy-log"),
    btnClearLog: document.getElementById("btn-clear-log"),
    logOutput: document.getElementById("log-output"),
    liveAnnouncer: document.getElementById("live-announcer"),
  };

  let eventSource = null;
  let isRunning = false;
  let announceBuffer = [];
  let announceTimer = null;
  let closingSent = false;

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
    isRunning = state === "running";
    els.statusMessage.textContent = message || "대기 중입니다.";
    els.statusMessage.classList.remove("is-running", "is-error", "is-done");
    if (state === "running") {
      els.statusMessage.classList.add("is-running");
    } else if (state === "error") {
      els.statusMessage.classList.add("is-error");
    } else if (state === "done") {
      els.statusMessage.classList.add("is-done");
    }
    els.btnRun.disabled = isRunning;
    els.btnStop.disabled = !isRunning;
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
      els.chkResume.checked = Boolean(cfg.resume_session);
      els.chkAnnounce.checked = cfg.announce_lines !== false;

      // 제미나이 CLI가 없는 환경(예: 맥 초기 테스트)이고 저장된 모드가 기본값일 때 안내 유지
      setSelectedMode(cfg.mode || (env.gemini_available ? "gemini" : "demo"));

      els.logOutput.value = "";
      const logs = Array.isArray(snap.logs) ? snap.logs : [];
      for (const entry of logs) {
        appendLogEntry(entry, false);
      }
      renderErrorGuide(snap.error_guide || null);
      updateStatus(snap.state || "idle", snap.status_message || "대기 중입니다.");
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
          updateStatus(msg.state, msg.status_message);
        } else if (msg.type === "error_guide") {
          renderErrorGuide(msg.error_guide);
        } else if (msg.type === "cleared") {
          els.logOutput.value = "";
          renderErrorGuide(null);
          updateStatus(msg.state || "idle", msg.status_message || "로그를 비웠습니다.");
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
    if (isRunning) return;
    const prompt = els.inputPrompt.value.trim();
    const workdir = els.inputWorkdir.value.trim();
    const mode = getSelectedMode();
    const resumeSession = Boolean(els.chkResume.checked);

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
      }),
    });

    if (!ok || !data.ok) {
      updateStatus("error", data.error || "작업을 시작하지 못했습니다.");
      return;
    }
    if (data.workdir) {
      els.inputWorkdir.value = data.workdir;
    }
  }

  async function handleStop() {
    if (!isRunning) return;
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

  async function handleEnvCheck() {
    const workdir = encodeURIComponent(els.inputWorkdir.value.trim());
    const { ok, data } = await apiJson(`/api/env-check?workdir=${workdir}`);
    if (ok && data.ok) {
      renderEnvItems(data.env);
      updateStatus("done", "환경 점검 결과를 표시했습니다.");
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

  async function handleShutdown() {
    closingSent = true;
    updateStatus("idle", "바딩이 프로그램을 종료합니다. 창을 닫아 주세요.");
    try {
      await apiJson("/shutdown", { method: "POST" });
    } catch (_err) {
      // 이미 종료됨
    }
    window.setTimeout(() => {
      window.close();
    }, 300);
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

    els.chkAnnounce.addEventListener("change", () => {
      saveSettings({ announce_lines: Boolean(els.chkAnnounce.checked) });
    });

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
    els.btnEnvCheck.addEventListener("click", handleEnvCheck);
    els.btnEnvClose.addEventListener("click", () => {
      els.envPanel.hidden = true;
      els.btnEnvCheck.focus();
    });
    els.btnClearLog.addEventListener("click", handleClearLog);
    els.btnCopyLog.addEventListener("click", handleCopyLog);
    els.btnShutdown.addEventListener("click", handleShutdown);

    // 생존 신호(heartbeat) 전송 (20초 주기)
    window.setInterval(() => {
      if (closingSent) return;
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
