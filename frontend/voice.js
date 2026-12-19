// Voz: STT contínuo (Web Speech API com auto-restart) + TTS estilo JARVIS.
// Inclui workarounds dos bugs conhecidos do Chrome:
//   - speechSynthesis trava em utterances subsequentes -> keep-alive (pause/resume)
//   - utterance pode ser GC antes de disparar onend -> manter ref
//   - cancel() seguido de speak() imediato perde callbacks -> pequeno delay

class Voice {
    constructor() {
        this.recognition = null;
        this.synthVoice = null;
        this.listening = false;       // sessão de STT ativa
        this.alwaysOn = false;         // modo "sempre ligado"
        this.suspended = false;        // pausado (durante TTS pra evitar feedback)
        this.speaking = false;         // JARVIS está falando agora
        this._restartTimer = null;
        this._fakeAudioId = null;
        this._keepAliveId = null;
        this._currentUtt = null;
        this._safetyTimer = null;

        // TTS backend (Coqui XTTS-v2 local)
        this._currentAudio = null;     // <audio> element atualmente tocando
        this._backendTTSDisabled = false; // se já falhou uma vez, desliga até próxima sessão
        this._stream = null;              // fila de frases da resposta em andamento
        this._streamFallbackText = '';

        // Botão TTS (Ctrl+T) — quando true, JARVIS não fala, só mostra no chat.
        // Persiste em localStorage.
        try {
            this.muted = localStorage.getItem('jarvis.tts.muted') === '1';
        } catch (_) {
            this.muted = false;
        }

        // Callbacks
        this.onTranscript    = null;
        this.onListenStart   = null;
        this.onListenEnd     = null;
        this.onSpeakStart    = null;
        this.onSpeakEnd      = null;
        this.onAudioFrame    = null;
        this.onAlwaysOnChange = null;

        this._initRecognition();
        this._initSynthesis();
    }

    setMuted(muted) {
        this.muted = !!muted;
        try { localStorage.setItem('jarvis.tts.muted', this.muted ? '1' : '0'); } catch (_) {}
        if (this.muted) {
            // Corta qualquer fala em andamento
            this.cancel();
        }
        if (this.onMutedChange) this.onMutedChange(this.muted);
    }

    toggleMuted() { this.setMuted(!this.muted); }

    _initRecognition() {
        const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
        if (!SR) {
            console.warn('[voice] SpeechRecognition indisponível.');
            return;
        }
        const rec = new SR();
        rec.lang = 'pt-BR';
        rec.continuous = true;        // <-- SEMPRE LIGADO
        rec.interimResults = false;
        rec.maxAlternatives = 1;

        rec.onstart = () => {
            this.listening = true;
            console.log('[voice] STT start');
            if (this.onListenStart) this.onListenStart();
        };

        rec.onresult = (e) => {
            for (let i = e.resultIndex; i < e.results.length; i++) {
                const res = e.results[i];
                if (res.isFinal) {
                    const text = (res[0].transcript || '').trim();
                    if (text && this.onTranscript) {
                        console.log('[voice] transcript:', text);
                        this.onTranscript(text);
                    }
                }
            }
        };

        rec.onerror = (e) => {
            console.warn('[voice] STT error:', e.error);
            // permissão negada -> desliga sempre-ligado
            if (e.error === 'not-allowed' || e.error === 'service-not-allowed') {
                this.alwaysOn = false;
                if (this.onAlwaysOnChange) this.onAlwaysOnChange(false);
            }
            // 'no-speech', 'audio-capture', 'network' -> auto-restart pelo onend
        };

        rec.onend = () => {
            this.listening = false;
            console.log('[voice] STT end (alwaysOn=' + this.alwaysOn + ', suspended=' + this.suspended + ')');
            if (this.onListenEnd) this.onListenEnd();
            if (this.alwaysOn && !this.suspended) {
                this._scheduleRestart(250);
            }
        };

        this.recognition = rec;
    }

    _initSynthesis() {
        const pickVoice = () => {
            const voices = speechSynthesis.getVoices();
            if (!voices.length) return;
            const pt = voices.filter(v => v.lang && v.lang.toLowerCase().startsWith('pt'));

            // Prioridade: vozes neurais (Online/Natural) masculinas pt-BR > Daniel/Antonio padrão
            const tests = [
                v => /antonio.*(natural|online)|antonio.*neural/i.test(v.name) && /pt-?BR/i.test(v.lang),
                v => /daniel.*(natural|online)|daniel.*neural/i.test(v.name) && /pt-?BR/i.test(v.lang),
                v => /(natural|online|neural)/i.test(v.name) && /pt-?BR/i.test(v.lang),
                v => /(natural|online|neural)/i.test(v.name) && /pt/i.test(v.lang),
                v => /antonio|daniel|paulo|ricardo|francisco/i.test(v.name),
                v => v.lang === 'pt-BR',
                v => v.lang.toLowerCase().startsWith('pt'),
            ];
            for (const test of tests) {
                const found = pt.find(test) || voices.find(test);
                if (found) {
                    this.synthVoice = found;
                    console.log('[voice] usando:', found.name, '/', found.lang);
                    return;
                }
            }
            this.synthVoice = voices[0];
        };
        pickVoice();
        if (typeof speechSynthesis !== 'undefined' && speechSynthesis.onvoiceschanged !== undefined) {
            speechSynthesis.onvoiceschanged = pickVoice;
        }
    }

    // --- API pública ---

    enableAlwaysOn() {
        if (!this.recognition) return false;
        if (this.alwaysOn) return true;
        this.alwaysOn = true;
        this._tryStart();
        if (this.onAlwaysOnChange) this.onAlwaysOnChange(true);
        return true;
    }

    disableAlwaysOn() {
        this.alwaysOn = false;
        this._cancelRestart();
        if (this.recognition && this.listening) {
            try { this.recognition.stop(); } catch(_) {}
        }
        if (this.onAlwaysOnChange) this.onAlwaysOnChange(false);
    }

    /** Pausa o mic enquanto JARVIS fala (evita feedback). */
    suspend() {
        this.suspended = true;
        this._cancelRestart();
        if (this.recognition && this.listening) {
            try { this.recognition.abort(); } catch(_) {}
        }
    }

    resume() {
        this.suspended = false;
        if (this.alwaysOn) this._scheduleRestart(250);
    }

    speak(text) {
        if (!text) {
            console.warn('[voice] speak ignorado (texto vazio)');
            return;
        }

        // TTS mudo via botão — emite start/end pro orb não travar em "speaking".
        if (this.muted) {
            console.log('[voice] muted — pulando síntese');
            if (this.onSpeakStart) this.onSpeakStart();
            setTimeout(() => { if (this.onSpeakEnd) this.onSpeakEnd(); }, 30);
            return;
        }

        // Limpa estado anterior — força reset, mesmo se algo travou.
        this._forceResetSpeech();

        // Tenta o TTS local (XTTS-v2 com voz clonada do JARVIS).
        // Se não responder ou tiver falhado uma vez, cai pra Web Speech API.
        if (!this._backendTTSDisabled) {
            this._doSpeakBackend(text).catch((err) => {
                console.warn('[voice] backend TTS falhou — fallback Web Speech:', err);
                this._backendTTSDisabled = true;
                if (window.speechSynthesis) {
                    setTimeout(() => this._doSpeak(text), 80);
                } else {
                    this._forceResetSpeech();
                }
            });
        } else if (window.speechSynthesis) {
            setTimeout(() => this._doSpeak(text), 80);
        }
    }

    async _doSpeakBackend(text) {
        // Inicia spinner/estado de fala antes mesmo de receber o áudio,
        // pra UI reagir (mic-off, orb pulsando).
        this.speaking = true;
        if (this.onSpeakStart) this.onSpeakStart();
        this.suspend();

        // Timeout generoso pra primeira request (carga do modelo + síntese em CPU),
        // mas não infinito — se o servidor travar, cai pra Web Speech.
        const ctrl = new AbortController();
        const timeoutMs = 180000;
        const timer = setTimeout(() => ctrl.abort(), timeoutMs);

        let resp;
        try {
            resp = await fetch('/api/tts', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text, language: 'pt' }),
                signal: ctrl.signal,
            });
        } catch (err) {
            clearTimeout(timer);
            this.speaking = false;
            if (this.onSpeakEnd) this.onSpeakEnd();
            this.resume();
            throw new Error('fetch falhou: ' + (err && err.message || err));
        }
        clearTimeout(timer);

        if (!resp.ok) {
            let detail = '';
            try { detail = (await resp.json()).error || ''; } catch (_) {}
            this.speaking = false;
            if (this.onSpeakEnd) this.onSpeakEnd();
            this.resume();
            throw new Error(`HTTP ${resp.status}${detail ? ' — ' + detail : ''}`);
        }

        const blob = await resp.blob();
        if (!blob || blob.size < 100) {
            this.speaking = false;
            if (this.onSpeakEnd) this.onSpeakEnd();
            this.resume();
            throw new Error('WAV vazio (' + (blob && blob.size) + ' bytes)');
        }
        console.log('[voice] backend TTS recebido:', (blob.size / 1024).toFixed(1), 'KB');

        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        audio.preload = 'auto';
        this._currentAudio = audio;

        // "Fake audio frames" pra waveform/orb reagirem enquanto toca.
        this._fakeAudio();

        return new Promise((resolve, reject) => {
            let finished = false;
            const finish = (reason) => {
                if (finished) return;
                finished = true;
                console.log('[voice] backend TTS finish:', reason);
                this.speaking = false;
                this._stopFakeAudio();
                this._currentAudio = null;
                try { URL.revokeObjectURL(url); } catch (_) {}
                if (this.onSpeakEnd) this.onSpeakEnd();
                this.resume();
                resolve();
            };

            audio.onended = () => finish('ended');
            audio.onerror = (e) => {
                const code = audio.error && audio.error.code;
                console.warn('[voice] audio error code=', code, e);
                finish('error');
                reject(new Error('audio playback error code=' + code));
            };

            const playPromise = audio.play();
            if (playPromise && typeof playPromise.then === 'function') {
                playPromise.then(
                    () => console.log('[voice] audio.play() OK, duration:', audio.duration),
                    (err) => {
                        console.warn('[voice] audio.play() rejeitou:', err && err.name, err && err.message);
                        finish('play-reject');
                        reject(err);
                    },
                );
            }
        });
    }

    // ─── Fala em streaming: frase a frase, enquanto o LLM ainda escreve ───
    // app.js chama streamPush(frase) a cada frase completa e streamEnd() no
    // fim da resposta. Cada frase é sintetizada e tocada em ordem, então o
    // JARVIS começa a falar ~1-2 s depois da primeira frase, em vez de
    // esperar a resposta inteira + a síntese inteira.

    streamPush(text) {
        text = (text || '').trim();
        // Sem letra nem número (só emoji/pontuação) não há o que falar.
        if (!text || this.muted || !/[\p{L}\p{N}]/u.test(text)) return;

        // Backend já falhou nesta sessão: junta tudo e fala no streamEnd().
        if (this._backendTTSDisabled) {
            this._streamFallbackText = (this._streamFallbackText || '') + ' ' + text;
            return;
        }

        let s = this._stream;
        if (!s || s.ended) {
            // Resposta nova: corta qualquer fala anterior e abre a fila.
            this._forceResetSpeech();
            s = this._stream = {
                texts: [], blobs: [], ended: false, dead: false,
                fetching: false, playing: false, failedRest: null,
                ctrl: new AbortController(),
            };
            this.speaking = true;
            if (this.onSpeakStart) this.onSpeakStart();
            this.suspend();
        }
        s.texts.push(text);
        this._streamFetchLoop(s);
    }

    streamEnd() {
        if (this.muted) {
            if (this.onSpeakStart) this.onSpeakStart();
            setTimeout(() => { if (this.onSpeakEnd) this.onSpeakEnd(); }, 30);
            return;
        }
        if (this._streamFallbackText) {
            const rest = this._streamFallbackText;
            this._streamFallbackText = '';
            this.speak(rest);
            return;
        }
        const s = this._stream;
        if (!s) {
            // Nada falável chegou (ex.: resposta só com emoji): libera a UI.
            setTimeout(() => { if (this.onSpeakEnd) this.onSpeakEnd(); }, 30);
            return;
        }
        s.ended = true;
        this._streamPlayNext(s);
    }

    /** Sintetiza as frases da fila, uma por vez e em ordem. */
    async _streamFetchLoop(s) {
        if (s.fetching) return;   // o loop já em andamento pega as novas
        s.fetching = true;
        while (!s.dead && s.texts.length) {
            const text = s.texts.shift();
            try {
                const blob = await this._fetchTTS(text, s.ctrl.signal);
                if (s.dead) return;
                s.blobs.push(blob);
                this._streamPlayNext(s);
            } catch (err) {
                if (s.dead) return;
                console.warn('[voice] backend TTS falhou — fallback Web Speech:', err);
                this._backendTTSDisabled = true;
                s.failedRest = [text, ...s.texts].join(' ');
                s.texts = [];
                break;
            }
        }
        s.fetching = false;
        this._streamPlayNext(s);
    }

    _streamPlayNext(s) {
        if (s.dead || s.playing) return;
        if (s.blobs.length) {
            s.playing = true;
            const next = () => { s.playing = false; this._streamPlayNext(s); };
            this._playBlob(s.blobs.shift()).then(next, next);
            return;
        }
        if (s.fetching) return;   // próxima frase ainda sendo sintetizada
        if (s.failedRest !== null) {
            // Backend caiu no meio: o resto vai pela voz do navegador.
            const rest = s.failedRest;
            s.dead = true;
            this._stream = null;
            if (window.speechSynthesis && rest) setTimeout(() => this._doSpeak(rest), 80);
            else this._forceResetSpeech();
            return;
        }
        if (s.ended && !s.texts.length) {
            s.dead = true;
            this._stream = null;
            this.speaking = false;
            this._stopFakeAudio();
            if (this.onSpeakEnd) this.onSpeakEnd();
            this.resume();
        }
    }

    async _fetchTTS(text, signal) {
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), 180000);
        if (signal) signal.addEventListener('abort', () => ctrl.abort(), { once: true });
        try {
            const resp = await fetch('/api/tts', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text, language: 'pt' }),
                signal: ctrl.signal,
            });
            if (!resp.ok) {
                let detail = '';
                try { detail = (await resp.json()).error || ''; } catch (_) {}
                throw new Error(`HTTP ${resp.status}${detail ? ' — ' + detail : ''}`);
            }
            const blob = await resp.blob();
            if (!blob || blob.size < 100) throw new Error('WAV vazio');
            return blob;
        } finally {
            clearTimeout(timer);
        }
    }

    /** Toca um WAV e resolve quando terminar (ou der erro / for interrompido). */
    _playBlob(blob) {
        return new Promise((resolve) => {
            const url = URL.createObjectURL(blob);
            const audio = new Audio(url);
            audio.preload = 'auto';
            this._currentAudio = audio;
            this._fakeAudio();
            let finished = false;
            const finish = () => {
                if (finished) return;
                finished = true;
                if (this._currentAudio === audio) this._currentAudio = null;
                try { URL.revokeObjectURL(url); } catch (_) {}
                resolve();
            };
            audio.onended = finish;
            audio.onerror = finish;
            const p = audio.play();
            if (p && typeof p.catch === 'function') p.catch(finish);
        });
    }

    _doSpeak(text) {
        const utt = new SpeechSynthesisUtterance(text);
        if (this.synthVoice) utt.voice = this.synthVoice;
        utt.lang = 'pt-BR';
        utt.rate = 0.93;     // levemente mais lento, deliberado
        utt.pitch = 0.82;    // grave, estilo JARVIS
        utt.volume = 1.0;

        let finished = false;
        const finish = (reason) => {
            if (finished) return;
            finished = true;
            console.log('[voice] speak finish:', reason);
            this.speaking = false;
            this._stopKeepAlive();
            this._stopFakeAudio();
            this._stopSafetyTimer();
            this._currentUtt = null;
            if (this.onSpeakEnd) this.onSpeakEnd();
            this.resume();
        };

        utt.onstart = () => {
            console.log('[voice] speak start (' + text.length + ' chars)');
            this.speaking = true;
            if (this.onSpeakStart) this.onSpeakStart();
            this._fakeAudio();
            this._startKeepAlive();
        };
        utt.onend   = () => finish('onend');
        utt.onerror = (e) => {
            console.warn('[voice] speak error:', e && e.error);
            finish('onerror:' + (e && e.error));
        };

        this._currentUtt = utt;       // mantém ref (bug do GC)
        this.suspend();                // mic OFF durante a fala

        try {
            speechSynthesis.speak(utt);
        } catch (e) {
            console.error('[voice] speak throw:', e);
            finish('throw');
            return;
        }

        // Safety: se em 1.5s nada começar, tenta de novo (Chrome às vezes engole)
        this._stopSafetyTimer();
        this._safetyTimer = setTimeout(() => {
            if (!this.speaking && !finished) {
                console.warn('[voice] speak não iniciou — re-disparando');
                try {
                    speechSynthesis.cancel();
                    speechSynthesis.speak(utt);
                } catch (_) {}
            }
        }, 1500);
    }

    /** Interrompe a fala atual (ESC, clique no orb, etc). */
    cancel() {
        console.log('[voice] cancel()');
        this._forceResetSpeech();
    }

    _forceResetSpeech() {
        if (this._stream) {
            // Mata a fila de frases em andamento (fetches + reprodução).
            this._stream.dead = true;
            try { this._stream.ctrl.abort(); } catch (_) {}
            this._stream = null;
        }
        this._streamFallbackText = '';
        if (window.speechSynthesis) {
            try { speechSynthesis.cancel(); } catch (_) {}
        }
        if (this._currentAudio) {
            try { this._currentAudio.pause(); } catch (_) {}
            try { this._currentAudio.src = ''; } catch (_) {}
            this._currentAudio = null;
        }
        this.speaking = false;
        this._stopFakeAudio();
        this._stopKeepAlive();
        this._stopSafetyTimer();
        this._currentUtt = null;
        // Garante mic ON de novo se sempre-ligado.
        this.suspended = false;
        if (this.alwaysOn) this._scheduleRestart(200);
        if (this.onSpeakEnd) this.onSpeakEnd();
    }

    // --- Internos ---

    _tryStart() {
        if (!this.recognition) return;
        if (this.listening || this.suspended) return;
        try {
            this.recognition.start();
        } catch (e) {
            // Já iniciado, ou erro genérico — agenda nova tentativa.
            this._scheduleRestart(500);
        }
    }

    _scheduleRestart(delay) {
        this._cancelRestart();
        this._restartTimer = setTimeout(() => {
            this._restartTimer = null;
            if (this.alwaysOn && !this.suspended) this._tryStart();
        }, delay);
    }

    _cancelRestart() {
        if (this._restartTimer) {
            clearTimeout(this._restartTimer);
            this._restartTimer = null;
        }
    }

    _fakeAudio() {
        this._stopFakeAudio();
        this._fakeAudioId = setInterval(() => {
            if (this.onAudioFrame) this.onAudioFrame(0.4 + Math.random() * 0.6);
        }, 60);
    }

    _stopFakeAudio() {
        if (this._fakeAudioId) {
            clearInterval(this._fakeAudioId);
            this._fakeAudioId = null;
        }
        if (this.onAudioFrame) this.onAudioFrame(0);
    }

    /** Workaround do bug "speechSynthesis pausa após ~15s no Chrome". */
    _startKeepAlive() {
        this._stopKeepAlive();
        this._keepAliveId = setInterval(() => {
            if (window.speechSynthesis && speechSynthesis.speaking) {
                try {
                    speechSynthesis.pause();
                    speechSynthesis.resume();
                } catch (_) {}
            }
        }, 5000);
    }

    _stopKeepAlive() {
        if (this._keepAliveId) {
            clearInterval(this._keepAliveId);
            this._keepAliveId = null;
        }
    }

    _stopSafetyTimer() {
        if (this._safetyTimer) {
            clearTimeout(this._safetyTimer);
            this._safetyTimer = null;
        }
    }
}

window.voice = new Voice();
