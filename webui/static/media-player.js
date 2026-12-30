// MEDIA PLAYER FUNCTIONALITY
// ===============================

function initializeMediaPlayer() {
    const trackTitle = document.getElementById('track-title');
    const playButton = document.getElementById('play-button');
    const stopButton = document.getElementById('stop-button');
    const volumeSlider = document.getElementById('volume-slider');

    // Start in idle state (no track playing)
    const player = document.getElementById('media-player');
    if (player && !currentTrack) player.classList.add('idle');

    // Initialize HTML5 audio player
    audioPlayer = document.getElementById('audio-player');
    if (audioPlayer) {
        // Set up audio event listeners
        audioPlayer.addEventListener('timeupdate', updateAudioProgress);
        audioPlayer.addEventListener('timeupdate', npCrossfadeTick);
        audioPlayer.addEventListener('timeupdate', npPrepareMissingNearEnd);
        audioPlayer.addEventListener('timeupdate', npThrottledPositionState);
        audioPlayer.addEventListener('timeupdate', npMaybeSendNowPlaying);
        audioPlayer.addEventListener('timeupdate', npMaybeLogPlay);
        audioPlayer.addEventListener('timeupdate', npMaybeMarkScrobbleEligible);
        audioPlayer.addEventListener('ended', onAudioEnded);
        audioPlayer.addEventListener('error', onAudioError);
        audioPlayer.addEventListener('loadstart', onAudioLoadStart);
        audioPlayer.addEventListener('canplay', onAudioCanPlay);
        // Universal: once the visualizer routes this element through
        // npAudioContext, the element is silent while that context is
        // suspended. The 'play' event fires on EVERY playback start (every
        // code path, incl. ones that bypass setPlayingState), so resume here.
        audioPlayer.addEventListener('play', npEnsureAudioContextRunning);
        for (const change of ['play', 'pause', 'seeked', 'ended']) audioPlayer.addEventListener(change, npFollowChange);

        // Set initial volume — restore the saved level (Spotify-style), else 70%.
        const _savedVol = npLoadSavedVolume();
        const _initialVol = _savedVol === null ? 70 : _savedVol;
        audioPlayer.volume = _initialVol / 100;
        if (volumeSlider) volumeSlider.value = _initialVol;
        // Sync the modal slider/fill too once DOM is ready.
        syncVolumeUI(_initialVol);
    }

    // Track title click handled by initExpandedPlayer's media-player click handler

    // Media controls
    playButton.addEventListener('click', handlePlayPause);
    stopButton.addEventListener('click', handleStop);
    if (volumeSlider) volumeSlider.addEventListener('input', handleVolumeChange);

    // Progress bar controls
    const progressBar = document.getElementById('progress-bar');
    if (progressBar) {
        // Handle seeking
        progressBar.addEventListener('input', handleProgressBarChange);
        progressBar.addEventListener('mousedown', () => {
            progressBar.dataset.seeking = 'true';
        });
        progressBar.addEventListener('mouseup', () => {
            delete progressBar.dataset.seeking;
        });
    }

    // Update volume slider styling
    if (volumeSlider) volumeSlider.addEventListener('input', updateVolumeSliderAppearance);

    // Mini player prev / next buttons
    const miniPrevBtn = document.getElementById('mini-prev-btn');
    const miniNextBtn = document.getElementById('mini-next-btn');
    if (miniPrevBtn) miniPrevBtn.addEventListener('click', (e) => { e.stopPropagation(); playPreviousInQueue(); });
    if (miniNextBtn) miniNextBtn.addEventListener('click', (e) => { e.stopPropagation(); playNextInQueue(); });

    // Mini shuffle / repeat — share the modal handlers (which now sync both UIs)
    const miniShuffleBtn = document.getElementById('mini-shuffle-btn');
    const miniRepeatBtn = document.getElementById('mini-repeat-btn');
    if (miniShuffleBtn) miniShuffleBtn.addEventListener('click', (e) => { e.stopPropagation(); handleNpShuffle(); });
    if (miniRepeatBtn) miniRepeatBtn.addEventListener('click', (e) => { e.stopPropagation(); handleNpRepeat(); });

    // Auto-download is off by default and profile-scoped. A user must enable it
    // from the queue header before SoulSync starts background acquisitions.
    try { npAutoDownloadQueue = localStorage.getItem(npAutoDownloadStorageKey()) === '1'; } catch (_) {}

    // Restore a previously-saved queue (does not auto-play)
    npRestoreQueue();
}

function toggleMediaPlayerExpansion() {
    // No-op: controls are always visible in the new layout.
    // Kept for backward compatibility with any callers.
}

function extractTrackTitle(filename) {
    if (!filename) return null;

    // Strip the ``<source_id>||<display>`` prefix used by YouTube /
    // Tidal / Qobuz / torrent / usenet plugins to thread the source-
    // side identifier through ``filename`` without polluting the
    // display string. The id always comes first, the human title
    // after. If no separator is present, fall through with the raw
    // value so existing slskd / streaming-source paths are untouched.
    let title = filename;
    const sepIdx = title.indexOf('||');
    if (sepIdx >= 0) {
        title = title.slice(sepIdx + 2);
        // soundcloud keys carry the permalink too, id||url||name (#1911)
        const urlEnd = title.indexOf('||');
        if (urlEnd >= 0 && /^https?:\/\//.test(title)) {
            title = title.slice(urlEnd + 2);
        }
    }

    // Remove file extension
    title = title.replace(/\.[^/.]+$/, '');

    // Remove path components, keep only the filename
    title = title.split('/').pop().split('\\').pop();

    // Clean up common filename patterns
    title = title
        .replace(/^\d+\.?\s*/, '') // Remove track numbers at start
        .replace(/^\d+\s*-\s*/, '') // Remove "01 - " patterns
        .replace(/\s*-\s*\d{4}\s*$/, '') // Remove years at end
        .replace(/\s*\[\d+kbps\].*$/, '') // Remove bitrate info
        .replace(/\s*\(.*?\)\s*$/, '') // Remove parenthetical info at end
        .trim();

    return title || null;
}

function _stripSourceIdPrefix(value) {
    // Defensive cleanup for callers that pass a raw ``<source_id>||<display>``
    // string straight into setTrackInfo without first running
    // extractTrackTitle. The id always precedes the separator; the display
    // string follows. Strings with no separator pass through unchanged.
    if (!value || typeof value !== 'string') return value;
    const idx = value.indexOf('||');
    if (idx < 0) return value;
    return value.slice(idx + 2);
}

function setTrackInfo(track) {
    currentTrack = track;
    window.__ssCurrentTrack = track;
    if (typeof window.getCurrentTrack !== 'function') {
        window.getCurrentTrack = function () { return currentTrack; };
    }
    npPlayLogged = false;   // new track — allow one play-log once it's heard a bit
    npPlayId = null;   // listening_history id for this play (for the scrobble-eligibility ping)
    npScrobbleEligibleSent = false;
    npNowPlayingSent = false;   // new track: tell the scrobble accounts once it really plays
    npPlayGeneration++;   // invalidate any in-flight log-play response for the previous track
    // Chat now-playing (opt-in, chat.js owns the gate + throttle). Never let a
    // chat problem break playback.
    try {
        if (typeof window.__ssNowPlaying === 'function') window.__ssNowPlaying(track);
    } catch (e) { /* chat not loaded / not in a room */ }
    // any page that marks the playing song (the library's songs) listens here
    window.dispatchEvent(new CustomEvent('ss:now-playing', { detail: track }));

    const trackTitleElement = document.getElementById('track-title');
    const trackTitle = _stripSourceIdPrefix(track.title) || 'Unknown Track';

    // Set up the HTML structure for scrolling
    trackTitleElement.innerHTML = `<span class="title-text">${escapeHtml(trackTitle)}</span>`;

    document.getElementById('artist-name').textContent = _stripSourceIdPrefix(track.artist) || 'Unknown Artist';
    document.getElementById('album-name').textContent = _stripSourceIdPrefix(track.album) || 'Unknown Album';
    npSetPreviewBadge(npElsewhereLabel(track));

    // Check if title needs scrolling (similar to GUI app)
    setTimeout(() => {
        checkAndEnableScrolling(trackTitleElement, trackTitle);
    }, 100); // Allow DOM to settle

    // Enable controls
    document.getElementById('play-button').disabled = false;
    document.getElementById('stop-button').disabled = false;

    // Hide no track message and expand player
    document.getElementById('no-track-message').classList.add('hidden');
    document.getElementById('media-player').classList.remove('idle');

    const gotoArtistBtn = document.getElementById('np-goto-artist');
    if (gotoArtistBtn) {
        // iss29-B08: a Library V2 track has no LEGACY artist id — `artist_id`
        // is correctly null — so this button was permanently disabled for the
        // whole of V2 playback. The V2 id travels separately and routes into
        // the Library page, which is where that artist actually lives.
        if (track.lib2_artist_id) {
            gotoArtistBtn.href = `/library?artist=${encodeURIComponent(track.lib2_artist_id)}`;
            gotoArtistBtn.style.pointerEvents = '';
            gotoArtistBtn.setAttribute('aria-disabled', 'false');
            gotoArtistBtn.tabIndex = 0;
        } else if (track.artist_id) {
            gotoArtistBtn.href = buildArtistDetailPath(track.artist_id, track.artist_source || null);
            gotoArtistBtn.style.pointerEvents = '';
            gotoArtistBtn.setAttribute('aria-disabled', 'false');
            gotoArtistBtn.tabIndex = 0;
        } else {
            gotoArtistBtn.href = '#';
            gotoArtistBtn.style.pointerEvents = 'none';
            gotoArtistBtn.setAttribute('aria-disabled', 'true');
            gotoArtistBtn.tabIndex = -1;
        }
        // Close the expanded now-playing modal when the user navigates
        // to the artist page — otherwise the modal sits open over the
        // page they just opened. ``_npGotoArtistHandlerAttached`` flag
        // keeps us from binding multiple listeners across setTrackInfo
        // calls (fires on every track change).
        if (!gotoArtistBtn._npGotoArtistHandlerAttached) {
            gotoArtistBtn.addEventListener('click', () => {
                if (gotoArtistBtn.getAttribute('aria-disabled') === 'true') return;
                try { closeNowPlayingModal(); } catch (e) { console.debug('closeNowPlayingModal failed:', e); }
            });
            gotoArtistBtn._npGotoArtistHandlerAttached = true;
        }
    }

    // Sync expanded player and media session
    updateNpTrackInfo();
    updateMediaSessionMetadata();
    updateMediaSessionPlaybackState();
    // Reset the lock-screen scrubber when duration becomes known for the new track.
    if (audioPlayer) audioPlayer.addEventListener('loadedmetadata', updateMediaSessionPositionState, { once: true });

    // Kick off lyrics fetch for the new track. The panel stays
    // collapsed by default — fetching in the background means the
    // user gets instant lyrics the first time they expand it.
    _npLyricsLoadForTrack({
        title: track.title,
        artist: track.artist,
        album: track.album,
        is_library: track.is_library,
        filename: track.filename,
    });
}

// a deezer clip (#1312) is 30 seconds of the song, not the song. the mini
// player says so here and now playing in its format badges, so a clip
// ending early never reads as a broken stream.
function npElsewhereLabel(track) {
    if (track?.is_preview) return '30 s clip';
    return track?.not_owned ? 'Not in your library' : '';
}

function npSetPreviewBadge(label) {
    const badge = document.getElementById('player-preview-badge');
    if (!badge) return;
    badge.hidden = !label;
    if (label) badge.textContent = label;
}

function checkAndEnableScrolling(element, text) {
    // Remove any existing scrolling class and reset styles
    element.classList.remove('scrolling');
    element.style.removeProperty('--scroll-distance');

    // Force a layout to get accurate measurements
    element.offsetWidth;

    // Get the inner text element
    const titleTextElement = element.querySelector('.title-text');
    if (!titleTextElement) return;

    // Check if text is wider than container
    const containerWidth = element.offsetWidth;
    const textWidth = titleTextElement.scrollWidth;

    // Enable scrolling if text is significantly wider than container
    if (textWidth > containerWidth + 15) {
        const scrollDistance = containerWidth - textWidth;
        element.style.setProperty('--scroll-distance', `${scrollDistance}px`);
        element.classList.add('scrolling');
        console.log(`📜 Enabled scrolling for title: "${text}"`);
        console.log(`📜 Container: ${containerWidth}px, Text: ${textWidth}px, Scroll: ${scrollDistance}px`);
    }
}


function clearTrack() {
    // Clear track state
    currentTrack = null;
    npFollowChange();
    window.__ssCurrentTrack = null;
    isPlaying = false;
    try {
        if (typeof window.__ssNowPlaying === 'function') window.__ssNowPlaying(null);
    } catch (e) { /* chat not loaded */ }
    window.dispatchEvent(new CustomEvent('ss:now-playing', { detail: null }));
    npSetPlayContext('');   // hide "Playing from" when nothing's playing

    const trackTitleElement = document.getElementById('track-title');
    trackTitleElement.innerHTML = '<span class="title-text">No track</span>';
    trackTitleElement.classList.remove('scrolling'); // Remove scrolling animation
    trackTitleElement.style.removeProperty('--scroll-distance'); // Clear CSS variable

    document.getElementById('artist-name').textContent = 'Unknown Artist';
    document.getElementById('album-name').textContent = 'Unknown Album';
    npSetPreviewBadge('');
    // Reset play button SVGs (don't use textContent — it destroys SVG children)
    const clearPlayBtn = document.getElementById('play-button');
    const clearPlayIcon = clearPlayBtn.querySelector('.play-icon');
    const clearPauseIcon = clearPlayBtn.querySelector('.pause-icon');
    if (clearPlayIcon) clearPlayIcon.style.display = '';
    if (clearPauseIcon) clearPauseIcon.style.display = 'none';
    clearPlayBtn.disabled = true;
    document.getElementById('stop-button').disabled = true;

    // Reset progress bar and time displays
    const progressBar = document.getElementById('progress-bar');
    const progressFill = document.getElementById('progress-fill');
    if (progressBar) {
        progressBar.value = 0;
        delete progressBar.dataset.seeking;
    }
    if (progressFill) {
        progressFill.style.width = '0%';
    }

    const currentTimeElement = document.getElementById('current-time');
    const totalTimeElement = document.getElementById('total-time');
    if (currentTimeElement) currentTimeElement.textContent = '0:00';
    if (totalTimeElement) totalTimeElement.textContent = '0:00';

    // Hide loading animation
    hideLoadingAnimation();

    // Show no track message and collapse player
    document.getElementById('no-track-message').classList.remove('hidden');
    document.getElementById('media-player').classList.add('idle');

    const gotoArtistBtn = document.getElementById('np-goto-artist');
    if (gotoArtistBtn) {
        gotoArtistBtn.href = '#';
        gotoArtistBtn.style.pointerEvents = 'none';
        gotoArtistBtn.setAttribute('aria-disabled', 'true');
        gotoArtistBtn.tabIndex = -1;
    }

    // Reset queue state
    npQueue = [];
    npQueueIndex = -1;
    npMore = null;

    // Sync expanded player and media session
    updateNpTrackInfo();
    updateNpPlayButton();
    updateNpProgress();
    renderNpQueue();
    updateNpPrevNextButtons();
    updateMediaSessionPlaybackState();
    stopSidebarVisualizer();
    if (npModalOpen) closeNowPlayingModal();

    console.log('🧹 Track cleared and media player reset');
}

function setPlayingState(playing) {
    isPlaying = playing;
    const playButton = document.getElementById('play-button');
    // Toggle SVG icons (don't use textContent — it destroys SVG children)
    const playIcon = playButton.querySelector('.play-icon');
    const pauseIcon = playButton.querySelector('.pause-icon');
    if (playIcon) playIcon.style.display = playing ? 'none' : '';
    if (pauseIcon) pauseIcon.style.display = playing ? '' : 'none';
    updateNpPlayButton();
    updateMediaSessionPlaybackState();

    // Sidebar audio visualizer
    if (playing) {
        npInitVisualizer();
        startSidebarVisualizer();
    } else {
        stopSidebarVisualizer();
    }
}

async function handlePlayPause() {
    // Use new streaming system toggle function
    togglePlayback();
}

async function handleStop() {
    // Tear down any in-flight crossfade so its second audio doesn't keep playing.
    npCancelCrossfade();
    // Use new streaming system stop function
    await stopStream();
    clearTrack();
}

function handleVolumeChange(event) {
    const volume = event.target.value;
    updateVolumeSliderAppearance();
    npPersistVolume(volume);

    // Update HTML5 audio player volume
    if (audioPlayer) {
        audioPlayer.volume = volume / 100;
    }

    // Sync modal volume and clear mute state
    npMuted = false;
    const npVol = document.getElementById('np-volume-slider');
    const npFill = document.getElementById('np-volume-fill');
    if (npVol) npVol.value = volume;
    if (npFill) npFill.style.width = volume + '%';
    updateNpMuteIcon();
}

function handleProgressBarChange(event) {
    // Handle seeking in the audio track
    if (!audioPlayer || !audioPlayer.duration) return;

    const progress = parseFloat(event.target.value);
    const newTime = (progress / 100) * audioPlayer.duration;

    console.log(`🎯 Seeking to ${formatTime(newTime)} (${progress.toFixed(1)}%)`);

    try {
        audioPlayer.currentTime = newTime;

        // Update visual progress immediately
        const progressFill = document.getElementById('progress-fill');
        if (progressFill) {
            progressFill.style.width = `${progress}%`;
        }

        // Update time displays immediately
        const currentTimeElement = document.getElementById('current-time');
        if (currentTimeElement) {
            currentTimeElement.textContent = formatTime(newTime);
        }

        // Sync modal progress
        const npBar = document.getElementById('np-progress-bar');
        const npFill = document.getElementById('np-progress-fill');
        const npTime = document.getElementById('np-current-time');
        if (npBar) npBar.value = progress;
        if (npFill) npFill.style.width = progress + '%';
        if (npTime) npTime.textContent = formatTime(newTime);
    } catch (error) {
        console.warn('⚠️ Seek failed:', error.message);
        // Reset progress bar to current position
        const actualProgress = (audioPlayer.currentTime / audioPlayer.duration) * 100;
        event.target.value = actualProgress;
        const progressFill = document.getElementById('progress-fill');
        if (progressFill) {
            progressFill.style.width = `${actualProgress}%`;
        }
    }
}

function updateVolumeSliderAppearance() {
    const slider = document.getElementById('volume-slider');
    if (!slider) return;
    const value = slider.value;
    slider.style.setProperty('--volume-percent', `${value}%`);
}

function showLoadingAnimation() {
    document.getElementById('loading-animation').classList.remove('hidden');
}

function hideLoadingAnimation() {
    document.getElementById('loading-animation').classList.add('hidden');
}

function setLoadingProgress(percentage) {
    const loadingAnimation = document.getElementById('loading-animation');
    const progressBar = loadingAnimation.querySelector('.loading-progress');
    const loadingText = loadingAnimation.querySelector('.loading-text');

    loadingAnimation.classList.remove('hidden');
    progressBar.style.width = `${percentage}%`;
    loadingText.textContent = `${Math.round(percentage)}%`;
}

// ===============================
// STREAMING FUNCTIONALITY
// ===============================

let _streamLock = false;

async function startStream(searchResult) {
    // Start streaming a track - handles same track toggle and new track streaming
    try {
        // Prevent multiple concurrent stream starts (rapid clicking)
        if (_streamLock) {
            console.log('⏳ Stream already starting, ignoring duplicate click');
            return;
        }

        console.log(`🎮 startStream() called with data:`, searchResult);

        // Check if this is the same track that's currently playing/loading
        const currentTrackId = currentTrack ? `${currentTrack.username}:${currentTrack.filename}` : null;
        const newTrackId = `${searchResult.username}:${searchResult.filename}`;

        console.log(`🎮 startStream() called for: ${searchResult.filename}`);
        console.log(`🎮 Current track ID: ${currentTrackId}`);
        console.log(`🎮 New track ID: ${newTrackId}`);

        if (currentTrackId === newTrackId && audioPlayer && !audioPlayer.paused) {
            // Same track clicked while playing - toggle pause
            console.log("🔄 Toggling playback for same track");
            togglePlayback();
            return;
        }

        // Same track clicked while PAUSED with audio still loaded — resume
        // instead of tearing the stream down and re-downloading it. readyState
        // guards the case where the stream never actually became playable, and
        // !ended keeps a click after natural completion on the restart path
        // (resuming at the very end would just instantly re-fire 'ended').
        if (currentTrackId === newTrackId && audioPlayer && audioPlayer.paused
                && !audioPlayer.ended && audioPlayer.src && audioPlayer.readyState >= 2) {
            console.log("▶️ Resuming paused stream for same track");
            togglePlayback();
            return;
        }

        // Lock to prevent duplicate stream starts
        _streamLock = true;

        // Different track or no current track - start new stream
        console.log("🎵 Starting new stream");

        // Stop current streaming/playback if any
        await stopStream();

        // Set track info and show loading state
        setTrackInfo({
            title: extractTrackTitle(searchResult.filename) || searchResult.title || 'Unknown Track',
            artist: searchResult.artist || searchResult.username || 'Unknown Artist',
            album: searchResult.album || 'Unknown Album',
            username: searchResult.username,
            filename: searchResult.filename,
            image_url: searchResult.image_url || searchResult.album_cover_url || null,
            is_preview: !!searchResult.preview,
            play_context: searchResult.play_context || null
        });

        showLoadingAnimation();
        setLoadingProgress(0);

        // Start streaming request
        const response = await fetch(API.stream.start, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(searchResult)
        });

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }

        const data = await response.json();

        if (!data.success) {
            throw new Error(data.error || 'Failed to start streaming');
        }

        console.log("✅ Stream started successfully");

        // Start status polling
        startStreamStatusPolling();

    } catch (error) {
        console.error('Error starting stream:', error);
        showToast(`Failed to start stream: ${error.message}`, 'error');
        hideLoadingAnimation();
        clearTrack();
    } finally {
        _streamLock = false;
    }
}

function startStreamStatusPolling() {
    // Start polling for stream status updates with retry logic
    if (streamStatusPoller) {
        clearInterval(streamStatusPoller);
    }

    // Reset polling state
    streamPollingRetries = 0;
    streamPollingInterval = 1000; // Reset to 1-second interval

    console.log('🔄 Starting enhanced stream status polling');
    updateStreamStatus(); // Initial check
    streamStatusPoller = setInterval(updateStreamStatus, streamPollingInterval);
}

function stopStreamStatusPolling() {
    // Stop polling for stream status updates
    if (streamStatusPoller) {
        clearInterval(streamStatusPoller);
        streamStatusPoller = null;
        streamPollingRetries = 0;
        streamPollingInterval = 1000; // Reset interval
        console.log('⏹️ Stopped stream status polling');
    }
}

// Phase 4: Track last known tool statuses to prevent repeated toasts on terminal states
let _lastToolStatus = {};

// Phase 5: Sync/Discovery/Scan WebSocket router functions
function updateSyncProgressFromData(data) {
    const pid = data.playlist_id;
    const callback = _syncProgressCallbacks[pid];
    if (callback) callback(data);
}

function updateDiscoveryProgressFromData(data) {
    const id = data.id;
    const callback = _discoveryProgressCallbacks[id];
    if (callback) callback(data);
}

function updateMediaScanFromData(data) {
    // Re-broadcast the frame verbatim, before this function's own guards — the
    // bridge is a pure transport hop, and the React card applies the same checks
    // itself. Kept here rather than in core.js so it travels with the handler.
    window.dispatchEvent(new CustomEvent('ss:media-scan', { detail: data }));

    if (!data.success || !data.status) return;
    const status = data.status;
    // `is_scanning` is a phantom field. Both this socket frame and
    // /api/scan/status return web_scan_manager.get_scan_status(), which reports
    // status: 'idle' | 'scheduled' | 'scanning' and has NEVER carried
    // is_scanning.
    const statusKey = status.status || 'unknown';
    const wasScanning = _lastMediaScanStatus === 'scanning';
    if (_lastMediaScanStatus === statusKey && statusKey !== 'scanning') return;
    _lastMediaScanStatus = statusKey;

    // P7 hardening: every element this handler used to write (#media-scan-*,
    // #media-scan-button) exists only inside the React tools page now, and the
    // card renders this same frame itself via ss:media-scan — a second writer
    // here would be mutating React-owned DOM. What survives app-wide is the
    // completion toast:
    if (statusKey !== 'idle') return;
    // A bare idle frame is not a finished scan — the server pushes scan:media
    // every 2s regardless of activity, and without this guard every page load
    // announced a completed scan.
    if (!wasScanning) return;
    // On the tools page the React card announces it; everywhere else this is
    // the only messenger.
    if (typeof currentPage !== 'undefined' && currentPage === 'tools') return;
    // the media server's scan is the admin's operational news (#2208)
    if (typeof _statusViewerIsAdmin === 'function' && !_statusViewerIsAdmin()) return;
    showToast('✅ Media scan completed', 'success', 3000);
}

let _wishlistAutoProcessingNotified = false;
function updateWishlistStatsFromData(data) {
    // Auto-processing detection: close modal and notify (once only)
    if (data.is_auto_processing) {
        if (!_wishlistAutoProcessingNotified) {
            if (currentPage === 'wishlist') navigateToPage('active-downloads');
            showToast('Wishlist auto-processing started. View progress in Download Manager.', 'info');
            _wishlistAutoProcessingNotified = true;
        }
        return;
    }
    // Reset flag when auto-processing ends
    _wishlistAutoProcessingNotified = false;
    // Store latest stats for countdown timer refresh
    _lastWishlistStats = data;
}

async function updateStreamStatus() {
    // Always poll over HTTP: stream state is per-listener (resolved from the
    // session cookie), and the old global 'tool:stream' socket broadcast could
    // only see the DEFAULT session — it told every real browser "stopped"
    // forever while this poller deferred to it. The poller only runs while a
    // stream is being prepared, so the 1s fetch is negligible.
    // Poll server for streaming progress and handle state changes with enhanced error recovery
    try {
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 10000); // 10-second timeout

        const response = await fetch(API.stream.status, {
            signal: controller.signal
        });

        clearTimeout(timeoutId);

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }

        const data = await response.json();

        // Reset retry count on successful response
        streamPollingRetries = 0;
        streamPollingInterval = 1000; // Reset to normal interval

        // Update current stream state
        currentStream.status = data.status;
        currentStream.progress = data.progress;

        switch (data.status) {
            case 'loading':
                setLoadingProgress(data.progress);
                // Update loading text with progress
                const loadingText = document.querySelector('.loading-text');
                if (loadingText && data.progress > 0) {
                    loadingText.textContent = `Downloading... ${Math.round(data.progress)}%`;
                }
                break;

            case 'queued':
                // Show queue status with better messaging
                const queueText = document.querySelector('.loading-text');
                if (queueText) {
                    queueText.textContent = 'Queuing with uploader...';
                }
                setLoadingProgress(0); // Reset progress for queue state
                break;

            case 'ready':
                // Stream is ready - start audio playback
                console.log('🎵 Stream ready, starting audio playback');
                stopStreamStatusPolling();
                // Restore player UI if JS state was wiped (e.g. page refresh)
                if (!currentTrack && data.track_info) {
                    const ti = data.track_info;
                    setTrackInfo({
                        title: ti.name || ti.title || 'Unknown Track',
                        artist: ti.artist || 'Unknown Artist',
                        album: ti.album || 'Unknown Album',
                        filename: ti.filename || '',
                        is_library: !!ti.is_library,
                        is_preview: !!ti.is_preview,
                        image_url: ti.image_url || null,
                        id: ti.id || null,
                        artist_id: ti.artist_id || null,
                        album_id: ti.album_id || null,
                    });
                }
                await startAudioPlayback();
                break;

            case 'error':
                console.error('❌ Streaming error:', data.error_message);
                stopStreamStatusPolling();
                hideLoadingAnimation();
                showToast(`Streaming error: ${data.error_message || 'Unknown error'}`, 'error');
                clearTrack();
                break;

            case 'stopped':
                // Handle stopped state — do NOT clear track here; explicit stop (handleStop)
                // calls clearTrack() directly. Clearing here collapses the player mid-playback
                // when the backend transitions to 'stopped' after audio naturally ends or during
                // queue track transitions.
                console.log('🛑 Stream stopped');
                stopStreamStatusPolling();
                hideLoadingAnimation();
                break;
        }

    } catch (error) {
        streamPollingRetries++;
        console.warn(`Stream status polling error (attempt ${streamPollingRetries}):`, error.message);

        if (streamPollingRetries >= maxStreamPollingRetries) {
            // Too many consecutive failures - give up
            console.error('❌ Stream status polling failed after maximum retries');
            stopStreamStatusPolling();
            hideLoadingAnimation();
            showToast('Lost connection to streaming server', 'error');
            clearTrack();
        } else {
            // Implement exponential backoff for retries
            const backoffMultiplier = Math.min(streamPollingRetries, 5); // Max 5x backoff
            streamPollingInterval = 1000 * backoffMultiplier;

            // Restart polling with new interval
            if (streamStatusPoller) {
                clearInterval(streamStatusPoller);
                streamStatusPoller = setInterval(updateStreamStatus, streamPollingInterval);
                console.log(`🔄 Retrying stream status polling with ${streamPollingInterval}ms interval`);
            }
        }
    }
}

// (updateStreamStatusFromData removed: it consumed the global 'tool:stream'
// socket broadcast, which could only carry the DEFAULT session's state — every
// real browser has its own per-listener stream session, so the broadcast told
// everyone "stopped" forever. Stream status is driven by the per-session HTTP
// poller (updateStreamStatus) exclusively.)

async function startAudioPlayback(isCurrent = () => true, signal, handoff = null, url = null) {
    // Start HTML5 audio playback of the streamed file with enhanced state management
    // `handoff` is the crossfade's second audio, still playing the track this
    // player is about to load; the player joins it where it is, then it stops.
    // `url`: where the sound is when it isn't this browser's stream session
    try {
        if (!audioPlayer) {
            throw new Error('Audio player not initialized');
        }

        // Show loading state while preparing audio
        const loadingText = document.querySelector('.loading-text');
        if (loadingText) {
            loadingText.textContent = 'Preparing playback...';
        }

        // Set audio source with cache-busting timestamp
        const audioUrl = url || `/stream/audio?t=${new Date().getTime()}`;
        console.log(`🎵 Loading audio from: ${audioUrl}`);

        // Clear any existing source first
        audioPlayer.pause();
        audioPlayer.currentTime = 0;
        audioPlayer.src = '';

        // Set new source
        audioPlayer.src = audioUrl;
        audioPlayer.load(); // Force reload

        // Wait for audio to be ready with promise-based approach
        await new Promise((resolve, reject) => {
            const timeout = setTimeout(() => {
                cleanup();
                reject(new Error('Audio loading timeout'));
            }, 15000); // 15-second timeout

            const cleanup = () => {
                clearTimeout(timeout);
                audioPlayer.removeEventListener('canplay', onCanPlay);
                audioPlayer.removeEventListener('error', onError);
                signal?.removeEventListener('abort', onAbort);
            };
            const onAbort = () => { cleanup(); reject(new Error('Playback superseded')); };
            const onCanPlay = () => {
                cleanup();
                clearTimeout(timeout);
                audioPlayer.removeEventListener('canplay', onCanPlay);
                audioPlayer.removeEventListener('error', onError);
                resolve();
            };

            const onError = (event) => {
                cleanup();
                clearTimeout(timeout);
                audioPlayer.removeEventListener('canplay', onCanPlay);
                audioPlayer.removeEventListener('error', onError);
                const error = event.target.error || new Error('Audio loading failed');
                reject(error);
            };

            signal?.addEventListener('abort', onAbort, { once: true });
            if (signal?.aborted || !isCurrent()) { onAbort(); return; }
            audioPlayer.addEventListener('canplay', onCanPlay);
            audioPlayer.addEventListener('error', onError);

            // If already ready, resolve immediately
            if (audioPlayer.readyState >= 3) { // HAVE_FUTURE_DATA
                onCanPlay();
            }
        });

        console.log('✅ Audio loaded and ready for playback');

        // Try to start playback with retry logic
        let retryCount = 0;
        const maxRetries = 3;

        while (retryCount < maxRetries) {
            try {
                if (!isCurrent()) return { status: 'superseded' };
                if (handoff && npXfadeHandoff === handoff) {
                    // Read the position as late as possible: the second audio
                    // has kept moving through the whole load. The lead covers
                    // the seek + start latency so the join lands level.
                    const at = handoff.currentTime + 0.15;
                    if (isFinite(at) && at > 0) { try { audioPlayer.currentTime = at; } catch (_) {} }
                }
                await audioPlayer.play();
                if (!isCurrent()) return { status: 'superseded' };
                if (handoff) npStopHandoff(handoff);
                console.log('✅ Audio playback started successfully');

                // Update UI to playing state
                hideLoadingAnimation();
                setPlayingState(true);

                // Show media player if hidden
                const noTrackMessage = document.getElementById('no-track-message');
                if (noTrackMessage) {
                    noTrackMessage.classList.add('hidden');
                }

                // Update volume to current slider value
                const volumeSlider = document.getElementById('volume-slider');
                if (volumeSlider) {
                    audioPlayer.volume = volumeSlider.value / 100;
                }

                // Enable play/stop buttons
                const playButton = document.getElementById('play-button');
                const stopButton = document.getElementById('stop-button');
                if (playButton) playButton.disabled = false;
                if (stopButton) stopButton.disabled = false;

                return { status: 'played' }; // HTMLMediaElement.play acknowledged playback.

            } catch (playError) {
                // the browser wants a click before sound starts (a page opened
                // by a link, a story that starts its own soundtrack): nothing is
                // wrong with the song, so no retries and no "Playback failed".
                // it stays loaded and the play button starts it (#2483)
                if (playError && playError.name === 'NotAllowedError') {
                    if (!isCurrent()) return { status: 'superseded' };
                    hideLoadingAnimation();
                    setPlayingState(false);
                    return { status: 'blocked' };
                }
                retryCount++;
                console.warn(`⚠️ Audio play attempt ${retryCount} failed:`, playError.message);

                if (retryCount >= maxRetries) {
                    throw playError; // Re-throw after max retries
                }

                // Wait before retry with exponential backoff
                await new Promise(resolve => setTimeout(resolve, 1000 * retryCount));
            }
        }

    } catch (error) {
        if (!isCurrent()) return { status: 'superseded' };
        console.error('❌ Error starting audio playback:', error);
        hideLoadingAnimation();

        // Provide user-friendly error messages
        let userMessage = 'Playback failed';

        if (error.message.includes('no supported source') ||
            error.message.includes('Not supported') ||
            error.message.includes('MEDIA_ELEMENT_ERROR')) {
            userMessage = 'Audio format not supported by your browser. Try downloading instead.';
        } else if (error.message.includes('network') || error.message.includes('fetch')) {
            userMessage = 'Network error - please check your connection';
        } else if (error.message.includes('decode')) {
            userMessage = 'Audio file is corrupted or incompatible';
        } else if (error.message.includes('timeout')) {
            userMessage = 'Audio loading timeout - file may be too large';
        } else if (error.message.includes('AbortError')) {
            userMessage = 'Playback was interrupted';
        }

        // a queue (the only caller with a signal) says it itself, with "Skipping
        // track" in front: said here too, every skipped song was announced twice
        if (!signal) showToast(userMessage, 'error');
        // Only clear track if not in queue playback mode — queue handles its own error recovery
        if (npQueue.length === 0) {
            clearTrack();
        }
        return { status: 'failed', error: userMessage };
    }
}

async function stopStream() {
    // Stop streaming and clean up all state
    try {
        // Stop status polling
        stopStreamStatusPolling();

        // Stop audio playback
        if (audioPlayer) {
            audioPlayer.pause();
            audioPlayer.src = '';
        }

        // Call backend stop endpoint
        const response = await fetch(API.stream.stop, { method: 'POST' });
        if (response.ok) {
            const data = await response.json();
            console.log('🛑 Stream stopped:', data.message);
        }

        // Reset UI state
        hideLoadingAnimation();
        setPlayingState(false);

        // Reset stream state
        currentStream = {
            status: 'stopped',
            progress: 0,
            track: null
        };

    } catch (error) {
        console.error('Error stopping stream:', error);
    }
}

function togglePlayback() {
    // Toggle play/pause for currently loaded audio
    if (!audioPlayer || !currentTrack) {
        console.log('⚠️ No audio player or track to toggle');
        return;
    }

    // stopped while it was still loading: there's nothing in it to go on with
    if (audioPlayer.paused && !audioPlayer.getAttribute('src') && npQueue[npQueueIndex]) {
        void playQueueItem(npQueueIndex);
        return;
    }

    if (audioPlayer.paused) {
        audioPlayer.play()
            .then(() => {
                setPlayingState(true);
                console.log('▶️ Resumed playback');
            })
            .catch(error => {
                console.error('Error resuming playback:', error);
                showToast('Failed to resume playback', 'error');
            });
    } else {
        audioPlayer.pause();
        setPlayingState(false);
        console.log('⏸️ Paused playback');
    }
}

// ===============================
// AUDIO EVENT HANDLERS
// ===============================

// Whether playback is past the 3s "prev restarts the track" threshold — the
// prev button's enabled state depends on it, but buttons only refresh on
// track/queue changes, so on queue item 0 prev sat disabled for the whole
// song. Refresh the buttons exactly when this boolean flips.
let _npPastRestartThreshold = false;

function updateAudioProgress() {
    // Update progress bar based on audio playback time
    if (!audioPlayer || !audioPlayer.duration) return;

    const pastRestart = audioPlayer.currentTime > 3;
    if (pastRestart !== _npPastRestartThreshold) {
        _npPastRestartThreshold = pastRestart;
        updateNpPrevNextButtons();
    }

    const progress = (audioPlayer.currentTime / audioPlayer.duration) * 100;

    // Update progress bar
    const progressBar = document.getElementById('progress-bar');
    const progressFill = document.getElementById('progress-fill');
    if (progressBar && !progressBar.dataset.seeking) {
        progressBar.value = progress;
        // Update visual progress fill
        if (progressFill) {
            progressFill.style.width = `${progress}%`;
        }
    }

    // Update time display
    const currentTimeElement = document.getElementById('current-time');
    const totalTimeElement = document.getElementById('total-time');

    if (currentTimeElement) {
        currentTimeElement.textContent = formatTime(audioPlayer.currentTime);
    }
    if (totalTimeElement) {
        totalTimeElement.textContent = formatTime(audioPlayer.duration);
    }

    // Sync expanded player modal
    if (npModalOpen) updateNpProgress();

    // Sync lyrics highlight when synced LRC is loaded.
    if (_npLyricsState.synced && _npLyricsState.lines.length) {
        _npLyricsHighlight(audioPlayer.currentTime);
    }
}

// ─────────────────────────────────────────────────────────────────
// Lyrics panel (now-playing modal)
// ─────────────────────────────────────────────────────────────────

// Module-level state for the currently-loaded lyrics. Reset on each
// track change. ``lines`` is an array of {time, text} for synced
// lyrics or null for plain text. ``activeIndex`` tracks the last
// highlighted line to avoid re-rendering on every timeupdate tick.
const _npLyricsState = {
    trackKey: null,
    lines: [],
    synced: false,
    activeIndex: -1,
    fetchInFlight: false,
    autoOpen: false,
};

function _npLyricsResetUI() {
    const content = document.getElementById('np-lyrics-content');
    const status = document.getElementById('np-lyrics-status');
    if (content) content.innerHTML = '<div class="np-lyrics-empty">No lyrics loaded</div>';
    if (status) status.textContent = '';
}

function _npLyricsParseLrc(synced) {
    // Parse a standard LRC string. Lines without a timestamp are
    // dropped (metadata tags like ``[ti:Title]`` aren't lyrics). The
    // same line can carry multiple timestamps — emit one entry per
    // timestamp so seeks land correctly when a chorus repeats.
    const out = [];
    if (!synced) return out;
    const re = /\[(\d+):(\d+(?:\.\d+)?)\]/g;
    synced.split(/\r?\n/).forEach(raw => {
        const stamps = [];
        let m;
        re.lastIndex = 0;
        while ((m = re.exec(raw)) !== null) {
            const minutes = parseInt(m[1], 10);
            const seconds = parseFloat(m[2]);
            if (!Number.isFinite(minutes) || !Number.isFinite(seconds)) continue;
            stamps.push(minutes * 60 + seconds);
        }
        if (!stamps.length) return;
        const text = raw.replace(re, '').trim();
        stamps.forEach(t => out.push({ time: t, text }));
    });
    out.sort((a, b) => a.time - b.time);
    return out;
}

function _npLyricsRenderSynced(lines) {
    const content = document.getElementById('np-lyrics-content');
    if (!content) return;
    if (!lines.length) {
        content.innerHTML = '<div class="np-lyrics-empty">No timestamped lyrics for this track</div>';
        return;
    }
    content.innerHTML = lines.map((line, idx) => {
        const safe = (line.text || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])) || '&nbsp;';
        return `<div class="np-lyrics-line" data-idx="${idx}" title="Jump to this line">${safe}</div>`;
    }).join('');

    // Click a line → seek playback to its timestamp (synced lyrics only).
    content.querySelectorAll('.np-lyrics-line').forEach(el => {
        el.addEventListener('click', () => {
            const idx = Number(el.dataset.idx);
            const line = _npLyricsState.lines[idx];
            if (!line || !audioPlayer || !isFinite(line.time)) return;
            try {
                audioPlayer.currentTime = line.time;
                if (audioPlayer.paused) audioPlayer.play().catch(() => {});
            } catch (_) {}
        });
    });
}

function _npLyricsRenderPlain(text) {
    const content = document.getElementById('np-lyrics-content');
    if (!content) return;
    const safe = (text || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    content.innerHTML = `<div class="np-lyrics-plain">${safe.replace(/\n/g, '<br>')}</div>`;
}

function _npLyricsHighlight(currentTime) {
    const { lines } = _npLyricsState;
    if (!lines.length) return;
    let idx = -1;
    // Binary-search style linear scan — N is small (200 lines max).
    for (let i = 0; i < lines.length; i++) {
        if (lines[i].time <= currentTime) idx = i;
        else break;
    }
    if (idx === _npLyricsState.activeIndex) return;
    _npLyricsState.activeIndex = idx;
    const content = document.getElementById('np-lyrics-content');
    if (!content) return;
    content.querySelectorAll('.np-lyrics-line').forEach((el, i) => {
        el.classList.remove('active', 'passed', 'upcoming');
        if (i === idx) el.classList.add('active');
        else if (i < idx) el.classList.add('passed');
        else el.classList.add('upcoming');
    });
    const activeEl = content.querySelector('.np-lyrics-line.active');
    if (activeEl) {
        // Smooth-scroll the active line into the middle of the lyrics body.
        const body = document.getElementById('np-lyrics-body');
        if (body) {
            const bodyRect = body.getBoundingClientRect();
            const lineRect = activeEl.getBoundingClientRect();
            const targetTop = (lineRect.top - bodyRect.top) - (bodyRect.height / 2) + (lineRect.height / 2);
            body.scrollTo({ top: body.scrollTop + targetTop, behavior: 'smooth' });
        }
    }
}

function _npLyricsTrackKey(track) {
    if (!track) return null;
    return `${track.title || ''}|${track.artist || ''}|${track.album || ''}`;
}

async function _npLyricsLoadForTrack(track) {
    const key = _npLyricsTrackKey(track);
    if (!key) return;
    if (_npLyricsState.trackKey === key) return;     // already loaded
    if (_npLyricsState.fetchInFlight) return;
    _npLyricsState.trackKey = key;
    _npLyricsState.lines = [];
    _npLyricsState.synced = false;
    _npLyricsState.activeIndex = -1;
    _npLyricsResetUI();
    const status = document.getElementById('np-lyrics-status');
    if (status) status.textContent = 'Fetching…';
    _npLyricsState.fetchInFlight = true;
    try {
        const resp = await fetch('/api/lyrics/fetch', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                title: _stripSourceIdPrefix(track.title) || '',
                artist: _stripSourceIdPrefix(track.artist) || '',
                album: _stripSourceIdPrefix(track.album) || '',
                duration: Math.round(audioPlayer?.duration || 0),
                file_path: track.is_library ? track.filename : null,
            }),
        });
        const data = await resp.json();
        if (_npLyricsState.trackKey !== key) return;    // track changed mid-fetch
        if (data && data.success) {
            if (data.synced) {
                const parsed = _npLyricsParseLrc(data.synced);
                if (parsed.length) {
                    _npLyricsState.synced = true;
                    _npLyricsState.lines = parsed;
                    _npLyricsRenderSynced(parsed);
                    if (status) status.textContent = 'Synced';
                    return;
                }
            }
            if (data.plain) {
                _npLyricsState.synced = false;
                _npLyricsState.lines = [];
                _npLyricsRenderPlain(data.plain);
                if (status) status.textContent = 'Plain';
                return;
            }
        }
        const content = document.getElementById('np-lyrics-content');
        if (content) {
            // A failed lookup (LRCLib rate-limited / 503 / rejected,
            // #1879) is NOT necessarily "no lyrics" — when the endpoint
            // returns an LRCLib reason, show that instead of the generic
            // copy. Anything else (a definitive miss, a raw server
            // error) keeps the old "No lyrics found" text.
            const empty = document.createElement('div');
            empty.className = 'np-lyrics-empty';
            empty.textContent = (data && data.error && (data.retryable || data.error.startsWith('LRCLib')))
                ? data.error : 'No lyrics found';
            content.replaceChildren(empty);
        }
        if (data && data.retryable && _npLyricsState.trackKey === key) {
            // Transient failure (#1879): don't let the already-loaded
            // guard pin this track as "done" forever — clearing the key
            // lets the next load attempt (this track starting again)
            // retry the fetch.
            _npLyricsState.trackKey = null;
        }
        if (status) status.textContent = '';
    } catch (e) {
        console.debug('lyrics fetch failed:', e);
        const content = document.getElementById('np-lyrics-content');
        if (content) content.innerHTML = '<div class="np-lyrics-empty">Lyrics unavailable</div>';
        if (_npLyricsState.trackKey === key) _npLyricsState.trackKey = null;  // network error is transient too
        if (status) status.textContent = '';
    } finally {
        _npLyricsState.fetchInFlight = false;
    }
}

function _npLyricsTogglePanel(forceOpen = null) {
    const panel = document.getElementById('np-lyrics-panel');
    const body = document.getElementById('np-lyrics-body');
    const toggle = document.getElementById('np-lyrics-toggle');
    if (!panel || !body || !toggle) return;
    const willOpen = forceOpen === null ? body.classList.contains('hidden') : forceOpen;
    if (willOpen) {
        body.classList.remove('hidden');
        panel.classList.remove('collapsed');
        toggle.setAttribute('aria-expanded', 'true');
    } else {
        body.classList.add('hidden');
        panel.classList.add('collapsed');
        toggle.setAttribute('aria-expanded', 'false');
    }
}

function _npLyricsInit() {
    const toggle = document.getElementById('np-lyrics-toggle');
    if (toggle && !toggle._lyricsBound) {
        toggle.addEventListener('click', () => _npLyricsTogglePanel());
        toggle._lyricsBound = true;
    }
}

function onAudioEnded() {
    // Handle audio playback completion
    console.log('🏁 Audio playback ended');
    setPlayingState(false);

    // Sleep timer "end of track": pause instead of advancing to the next track.
    if (npSleepEndOfTrack) { npFireSleepTimer(); return; }

    // Reset progress to beginning
    const progressBar = document.getElementById('progress-bar');
    const progressFill = document.getElementById('progress-fill');
    if (progressBar) {
        progressBar.value = 0;
    }
    if (progressFill) {
        progressFill.style.width = '0%';
    }

    const currentTimeElement = document.getElementById('current-time');
    if (currentTimeElement) {
        currentTimeElement.textContent = '0:00';
    }

    // If a crossfade is mid-flight it OWNS the advance to the next track —
    // bail so we don't double-advance (crossfade's npFinishCrossfade →
    // playQueueItem already handles it).
    if (npXfadeActive) return;

    // Repeat-one is handled by audioPlayer.loop (set in handleNpRepeat)
    // Auto-advance to next track if queue has a next item (guard against race conditions)
    if (npQueue.length > 0 && !npLoadingQueueItem) {
        if (npQueueHasNext()) { playNextInQueue(); return; }
    }

    // radio or an endless shuffle: fetch more and go on when the queue is exhausted
    if (npCanGrow() && !npLoadingQueueItem) npGrowQueue({ advance: true });
}

function onAudioError(event) {
    // Handle audio playback errors
    const error = event.target.error;
    console.error('❌ Audio error:', error);

    // Don't show error toast if it's just a format/codec issue and retrying
    if (error && error.code) {
        console.error(`Audio error code: ${error.code}, message: ${error.message || 'Unknown error'}`);

        // Only show user-facing errors for serious issues
        if (error.code === 4) { // MEDIA_ELEMENT_ERROR: Media not supported
            console.warn('⚠️ Media format not supported by browser, but streaming may still work');
            // Don't clear track or show error - let retry logic handle it
            return;
        }
    }

    hideLoadingAnimation();

    // Only clear track after a short delay to allow for recovery
    setTimeout(() => {
        if (audioPlayer && audioPlayer.error) {
            let userMessage = 'Audio format not supported by your browser. Try downloading instead.';

            if (error && error.code) {
                switch (error.code) {
                    case 1: // MEDIA_ERR_ABORTED
                        userMessage = 'Playback was stopped';
                        break;
                    case 2: // MEDIA_ERR_NETWORK
                        userMessage = 'Network error - please try again';
                        break;
                    case 3: // MEDIA_ERR_DECODE
                        userMessage = 'Audio file is corrupted or incompatible';
                        break;
                    case 4: // MEDIA_ERR_SRC_NOT_SUPPORTED
                        userMessage = 'Audio format not supported by your browser. Try downloading instead.';
                        break;
                }
            }

            showToast(userMessage, 'error');
            // Only clear track if not in queue playback — queue handles its own recovery
            if (npQueue.length === 0) {
                clearTrack();
            }
        }
    }, 2000);
}

function onAudioLoadStart() {
    // Handle audio load start
    console.log('🔄 Audio loading started');
}

function onAudioCanPlay() {
    // Handle when audio can start playing
    console.log('✅ Audio ready to play');
}

function formatTime(seconds) {
    // Format seconds as MM:SS
    if (!seconds || !isFinite(seconds)) return '0:00';

    const minutes = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${minutes}:${secs.toString().padStart(2, '0')}`;
}

function formatCountdownTime(seconds) {
    // Format seconds as countdown timer (e.g., "24m 13s", "2h 15m", "23h 59m")
    if (seconds === null || seconds === undefined || seconds < 0) return '';
    if (seconds === 0) return '0s';  // Show "0s" instead of hiding timer

    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    const secs = Math.floor(seconds % 60);

    if (hours > 0) {
        return `${hours}h ${minutes}m`;
    } else if (minutes > 0) {
        return `${minutes}m ${secs}s`;
    } else {
        return `${secs}s`;
    }
}

// ===============================
// AUDIO FORMAT SUPPORT DETECTION
// ===============================

function getFileExtension(filename) {
    if (!filename) return '';
    const ext = filename.toLowerCase().match(/\.([^.]+)$/);
    return ext ? ext[1] : '';
}

function isAudioFormatSupported(filename) {
    const ext = getFileExtension(filename);
    const supportedFormats = ['mp3', 'ogg', 'wav'];  // Most reliable formats
    const partialSupport = ['flac', 'aac', 'm4a', 'opus', 'webm'];  // Test browser support
    const unsupported = ['wma', 'ape', 'aiff'];  // Generally problematic

    if (supportedFormats.includes(ext)) {
        return true;
    }

    if (partialSupport.includes(ext)) {
        // Test if browser can actually play this format
        return canPlayAudioFormat(ext);
    }

    return false;  // Unsupported formats
}

function canPlayAudioFormat(extension) {
    const audio = document.createElement('audio');

    const mimeTypes = {
        'mp3': 'audio/mpeg',
        'ogg': 'audio/ogg; codecs="vorbis"',
        'wav': 'audio/wav',
        'flac': 'audio/flac',
        'aac': 'audio/aac',
        'm4a': 'audio/mp4; codecs="mp4a.40.2"',  // More specific M4A MIME type
        'opus': 'audio/ogg; codecs="opus"',
        'webm': 'audio/webm; codecs="opus"',
        'wma': 'audio/x-ms-wma'
    };

    const mimeType = mimeTypes[extension];
    if (!mimeType) {
        console.warn(`🎵 [FORMAT CHECK] No MIME type found for extension: ${extension}`);
        return false;
    }

    const canPlay = audio.canPlayType(mimeType);
    console.log(`🎵 [FORMAT CHECK] ${extension} (${mimeType}): ${canPlay}`);

    let isSupported = canPlay === 'probably' || canPlay === 'maybe';

    // Special handling for M4A - try fallback MIME types if first one fails
    if (!isSupported && extension === 'm4a') {
        const fallbackMimeTypes = ['audio/mp4', 'audio/x-m4a', 'audio/aac'];
        console.log(`🎵 [FORMAT CHECK] M4A failed with primary MIME type, trying fallbacks...`);

        for (const fallbackMime of fallbackMimeTypes) {
            const fallbackResult = audio.canPlayType(fallbackMime);
            console.log(`🎵 [FORMAT CHECK] M4A fallback (${fallbackMime}): ${fallbackResult}`);
            if (fallbackResult === 'probably' || fallbackResult === 'maybe') {
                isSupported = true;
                console.log(`🎵 [FORMAT CHECK] M4A supported with fallback MIME type: ${fallbackMime}`);
                break;
            }
        }
    }

    console.log(`🎵 [FORMAT CHECK] ${extension} final support result: ${isSupported}`);
    return isSupported;
}

// ===============================
// EXPANDED NOW PLAYING MODAL
// ===============================

let npModalOpen = false;
let npRepeatMode = 'off';     // 'off' | 'all' | 'one'
let npShuffleOn = false;
let npQueue = [];
let npQueueIndex = -1;
// what played, in the order it really played, and where in it we are now. it
// holds the queue's own rows, so adding, moving and removing songs can't put it
// out of step. a round is one pass of shuffle: every song in the queue once
let npPlayed = [];
let npPlayedAt = -1;
let npShuffleRound = 0;
// what shuffle plays next, settled before it's needed so "next" can say it:
// the songs asked for with "play next" first, then the one it drew itself
let npShuffleAsked = [];
let npShufflePick = null;
let npMuted = false;
let npPreMuteVolume = 70;
let npMediaSessionThrottle = 0;
let npLoadingQueueItem = false;
let npPlaybackGeneration = 0;
let npPlaybackAbort = new AbortController();
// Serialize server stream mutations; stale requests never start audio afterward.
let npPlaybackSetup = Promise.resolve();
window.cancelPendingPlayback = function () {
    npPlaybackGeneration += 1;
    npPlaybackAbort.abort();
    npPlaybackAbort = new AbortController();
    npLoadingQueueItem = false;
};
// something starts in the player app (/player lies over this page): this one
// stops where it is, and a song still on its way doesn't start after all
window.pauseLibraryPlayback = function () {
    const waiting = npLoadingQueueItem;
    window.cancelPendingPlayback();
    npCancelCrossfade();
    if (waiting) hideLoadingAnimation();
    if (audioPlayer) audioPlayer.pause();
    if (isPlaying) setPlayingState(false);
};
// ...and this one plays again after the player app had the media keys
window.claimLibraryKeys = function () {
    initMediaSession();
    updateMediaSessionMetadata();
    updateMediaSessionPlaybackState();
};
let npRadioMode = false;
let npRadioFrom = null;       // the song this radio started from, '' for none
let npRadioFetching = null;   // the queue a radio batch is on its way for
let npRadioAdvance = null;    // the song that ended (or was skipped) while it was
let npMore = null;            // an endless shuffle: {view, seed, after}, where its next songs come from
let npMoreFetching = null;    // the queue its next songs are on their way for
let npRecentlyPlayedIds = [];
let npAudioContext = null;
let npAnalyser = null;
let npMediaSource = null;
let npVizAnimFrame = null;
let npVizInitialized = false;
let npCrossfadeOn = false;
let npSleepMinutes = 0;       // 0 = off
let npSleepTimerId = null;
let npSleepEndOfTrack = false; // sleep when the current track ends
let npAutoDownloadQueue = false;
let npQueueRequestCounter = 0;
let npQueuePrefetchRequest = null;
let npQueuePrefetchReschedule = false;
let npQueuePrefetchTimer = null;
let npQueuePrefetchPoller = null;
const npQueuePrefetchBatchIds = new Set();
const NP_QUEUE_PREFETCH_TERMINAL = new Set(['failed', 'not_found', 'cancelled', 'quarantined']);

function npQueueIdentity(track) {
    if (track?.lib2_track_id != null) {
        return `lib2:${track.lib2_track_id}:${track.lib2_album_id ?? ''}:${track.release_edition_id ?? ''}:${track.profile_id ?? ''}:${track.library_owner_id ?? 'shared'}:${track.quality_profile_id ?? ''}`;
    }
    const source = String(track?.source || track?.metadata_source || '').trim().toLowerCase();
    const sourceId = String(track?.source_track_id || track?.spotify_track_id || track?.tidal_track_id ||
        track?.deezer_id || track?.itunes_track_id || track?.musicbrainz_recording_id || track?.track_id || '').trim();
    if (source && sourceId) return `source:${source}:${sourceId}`;
    const title = String(track?.title || track?.name || '').trim().toLowerCase();
    const artistValues = Array.isArray(track?.artists) ? track.artists : [];
    const artists = artistValues.map(value => String(typeof value === 'object' ? value?.name : value || '').trim().toLowerCase()).filter(Boolean);
    if (!artists.length) artists.push(String(track?.artist || track?.artist_name || '').trim().toLowerCase());
    const rawAlbum = track?.album;
    const album = String(typeof rawAlbum === 'object' ? (rawAlbum?.name || rawAlbum?.title || '') :
        (rawAlbum || track?.album_title || '')).trim().toLowerCase();
    return `metadata:${title}|${artists.join('|')}|${album}`;
}

function npPrepareQueueTrack(rawTrack) {
    const track = { ...(rawTrack || {}) };
    track.title = track.title || track.name || 'Unknown Track';
    track.name = track.name || track.title;
    if (!track.artist) {
        const first = Array.isArray(track.artists) ? track.artists[0] : null;
        track.artist = typeof first === 'object' ? first?.name : first;
    }
    track.artist = track.artist || track.artist_name || 'Unknown Artist';
    if (!Array.isArray(track.artists) || !track.artists.length) track.artists = [{ name: track.artist }];
    if (typeof track.album === 'object') track.album = track.album?.name || track.album?.title || '';
    track.album = track.album || track.album_title || 'Unknown Album';
    track.file_path = track.file_path || track.filename || '';
    track.filename = track.file_path;
    track.is_library = Boolean(track.file_path);
    track.playback_status = track.file_path ? 'ready' : (track.playback_status || 'missing');
    track._queue_identity = npQueueIdentity(track);
    if (!track._queue_request_id) {
        const existing = npQueue.find(item => item?._queue_identity === track._queue_identity && item?._queue_request_id);
        track._queue_request_id = existing?._queue_request_id ||
            `npq-${Date.now().toString(36)}-${(++npQueueRequestCounter).toString(36)}`;
    }
    return track;
}

function npPrepareQueueTracks(rawTracks) {
    const requestIdByIdentity = new Map();
    return (rawTracks || []).map(rawTrack => {
        const track = npPrepareQueueTrack(rawTrack);
        const sharedRequestId = requestIdByIdentity.get(track._queue_identity);
        if (sharedRequestId) {
            track._queue_request_id = sharedRequestId;
        } else {
            requestIdByIdentity.set(track._queue_identity, track._queue_request_id);
        }
        return track;
    });
}

function npQueueTrackNeedsDownload(track) {
    return Boolean(track && !track.file_path && track.title && track.artist &&
        !NP_QUEUE_PREFETCH_TERMINAL.has(track.playback_status));
}

function npAutoDownloadStorageKey() {
    const profile = String(window._currentProfileName || 'default');
    return `soulsync-queue-auto-download:${profile}`;
}

function npQueueStatusLabel(track) {
    switch (track?.playback_status) {
        case 'requesting': return 'Preparing…';
        case 'pending':
        case 'queued': return 'Queued';
        case 'searching': return 'Searching…';
        case 'downloading': return track.download_progress > 0 ? `Downloading ${Math.round(track.download_progress)}%` : 'Downloading…';
        case 'post_processing': return 'Verifying…';
        case 'ready': return 'Ready';
        case 'failed': return 'Download failed';
        case 'not_found': return 'Not found';
        case 'cancelled': return 'Cancelled';
        case 'quarantined': return 'Quarantined';
        default: return track?.file_path ? '' : npMissingLabel(track);
    }
}

function npApplyQueuePrefetchState(requestIds, state, finalPath = '', progress = 0, error = '', identity = {}) {
    const ids = new Set((requestIds || []).map(String));
    let changed = false;
    npQueue.forEach(track => {
        if (!ids.has(String(track?._queue_request_id || ''))) return;
        for (const field of ['lib2_track_id', 'lib2_album_id', 'release_edition_id',
            'quality_profile_id', 'profile_id', 'library_owner_id']) {
            if (Object.prototype.hasOwnProperty.call(identity, field)) track[field] = identity[field];
        }
        if (finalPath) {
            track.file_path = finalPath;
            track.filename = finalPath;
            track.is_library = true;
            track.playback_status = 'ready';
            track.playback_error = '';
        } else {
            track.playback_status = state || track.playback_status;
            track.download_progress = Number(progress || 0);
            track.playback_error = error || '';
        }
        changed = true;
    });
    return changed;
}

function npStartQueuePrefetchPolling() {
    if (npQueuePrefetchPoller || npQueuePrefetchBatchIds.size === 0) return;
    npQueuePrefetchPoller = setInterval(npPollQueuePrefetch, 2000);
    npPollQueuePrefetch();
}

function npStopQueuePrefetchPolling() {
    if (npQueuePrefetchPoller) clearInterval(npQueuePrefetchPoller);
    npQueuePrefetchPoller = null;
}

async function npPollQueuePrefetch() {
    if (npQueuePrefetchBatchIds.size === 0) {
        npStopQueuePrefetchPolling();
        return;
    }
    const query = [...npQueuePrefetchBatchIds].map(id => `batch_ids=${encodeURIComponent(id)}`).join('&');
    try {
        const response = await fetch(`/api/playback/queue/prefetch/status?${query}`, { cache: 'no-store' });
        const data = await response.json();
        if (!response.ok || !data.success) throw new Error(data.error || 'Queue download status unavailable');
        let changed = false;
        let refill = false;
        Object.entries(data.batches || {}).forEach(([batchId, batch]) => {
            const tasks = Array.isArray(batch?.tasks) ? batch.tasks : [];
            tasks.forEach(task => {
                const info = task.track_info || {};
                const requestIds = Array.isArray(info._queue_request_ids) && info._queue_request_ids.length
                    ? info._queue_request_ids
                    : [info._queue_request_id].filter(Boolean);
                if (!requestIds.length) return;
                const state = task.quarantine_entry_id ? 'quarantined' : String(task.status || 'queued');
                const finalPath = state === 'completed' ? String(task.final_file_path || '') : '';
                if ((finalPath || NP_QUEUE_PREFETCH_TERMINAL.has(state)) && npQueue.some(track =>
                    requestIds.includes(track._queue_request_id) && npQueueTrackNeedsDownload(track))) refill = true;
                changed = npApplyQueuePrefetchState(
                    requestIds,
                    finalPath ? 'ready' : state,
                    finalPath,
                    task.progress,
                    task.error_message,
                    info,
                ) || changed;
            });
            const terminal = ['complete', 'error', 'cancelled'].includes(batch?.phase) &&
                tasks.every(task => ['completed', 'failed', 'not_found', 'cancelled'].includes(task.status));
            if (terminal) npQueuePrefetchBatchIds.delete(batchId);
        });
        // A batch the server no longer reports (another library is selected
        // now, or it was cleaned up) can never finish here: stop asking.
        npQueuePrefetchBatchIds.forEach(id => { if (!data.batches?.[id]) npQueuePrefetchBatchIds.delete(id); });
        if (changed) renderNpQueue();
        if (refill) npScheduleQueuePrefetch();
        if (npQueuePrefetchBatchIds.size === 0) npStopQueuePrefetchPolling();
    } catch (error) {
        console.warn('Queue prefetch status failed:', error.message);
    }
}

async function npPrefetchMissingQueueTracks() {
    if (!npAutoDownloadQueue) return;
    if (npQueuePrefetchRequest) return npQueuePrefetchRequest;
    // Keep a short buffer ahead of the current song. A long native artist
    // queue must not start acquiring every release at once or overflow the
    // backend's request limit, leaving later rows stuck in "Preparing".
    const missing = npQueue.slice(Math.max(0, npQueueIndex)).filter(npQueueTrackNeedsDownload).slice(0, 25);
    if (!missing.length) return;
    missing.forEach(track => { track.playback_status = 'requesting'; });
    renderNpQueue();
    npQueuePrefetchRequest = (async () => {
        try {
            const response = await fetch('/api/playback/queue/prefetch', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ tracks: missing }),
            });
            const data = await response.json();
            if (!response.ok || !data.success) throw new Error(data.error || 'Could not prefetch queue');
            (data.items || []).forEach(item => {
                npApplyQueuePrefetchState(
                    item.request_ids || [],
                    item.state || 'queued',
                    item.final_path || '',
                    0,
                    item.error || '',
                    item,
                );
            });
            (data.batch_ids || []).forEach(id => npQueuePrefetchBatchIds.add(String(id)));
            if (data.queued > 0) showToast(`Preloading ${data.queued} missing queue track${data.queued === 1 ? '' : 's'}`, 'info');
            renderNpQueue();
            npStartQueuePrefetchPolling();
        } catch (error) {
            missing.forEach(track => {
                if (track.playback_status === 'requesting') {
                    track.playback_status = 'failed';
                    track.playback_error = error.message;
                }
            });
            renderNpQueue();
            showToast(`Queue prefetch failed: ${error.message}`, 'error');
        } finally {
            npQueuePrefetchRequest = null;
            if (npQueuePrefetchReschedule) {
                npQueuePrefetchReschedule = false;
                npScheduleQueuePrefetch();
            }
        }
    })();
    return npQueuePrefetchRequest;
}

function npScheduleQueuePrefetch() {
    if (!npAutoDownloadQueue) return;
    if (npQueuePrefetchRequest) {
        npQueuePrefetchReschedule = true;
        return;
    }
    if (npQueuePrefetchTimer) clearTimeout(npQueuePrefetchTimer);
    npQueuePrefetchTimer = setTimeout(() => {
        npQueuePrefetchTimer = null;
        npPrefetchMissingQueueTracks();
    }, 80);
}

async function npEnsureQueueTrackReady(track, isCurrent = () => true) {
    if (track?.file_path) return track;
    if (!npAutoDownloadQueue) throw new Error('Auto-download is disabled for missing queue tracks');
    await npPrefetchMissingQueueTracks();
    const deadline = Date.now() + 45 * 60 * 1000;
    while (!track.file_path && Date.now() < deadline) {
        if (!isCurrent()) throw new Error('Playback superseded');
        if (NP_QUEUE_PREFETCH_TERMINAL.has(track.playback_status)) {
            throw new Error(track.playback_error || npQueueStatusLabel(track));
        }
        await new Promise(resolve => setTimeout(resolve, 1500));
        if (!isCurrent()) throw new Error('Playback superseded');
        await npPollQueuePrefetch();
    }
    if (!track.file_path) throw new Error('Download timed out after 45 minutes');
    return track;
}

// ===============================
// PLAY IT WHEN IT'S READY
// ===============================

const NP_WAIT_POLL = 3000;
const NP_WAIT_LIMIT = 45 * 60 * 1000;   // nothing came in for this long: it won't
const npWaits = new Map();              // download batch id -> what's waited for
let npWaitPoller = null;
let npWaitPolling = false;

// what the button says. a song never cuts off the one that plays
function whenReadyLabel(batchId) {
    const wait = npWaits.get(String(batchId));
    if (wait) return wait.queue ? "Goes in the queue when it's ready" : "Plays when it's ready";
    return currentTrack && isPlaying ? "Add to queue when it's ready" : "Play when it's ready";
}

function isWaitingToPlay(batchId) {
    return npWaits.has(String(batchId));
}

// the songs of a download into the player as they come in, in the list's
// order: play it if nothing plays by then, else at the end of the queue.
// tracks: the rows the download was started with
function playWhenReady(batchId, tracks, name) {
    npWaits.set(String(batchId), {
        name,
        queue: Boolean(currentTrack && isPlaying),
        rows: tracks.map((track, i) => ({ track, at: track._original_index ?? i, state: 'waiting', path: '', link: null })),
        given: 0,       // how many of them were dealt with
        last: null,     // the last one that went into the queue
        lost: 0,
        moved: Date.now(),
    });
    if (!npWaitPoller) npWaitPoller = setInterval(npPollWaits, NP_WAIT_POLL);
    npPollWaits();
}

function cancelPlayWhenReady(batchId) {
    npWaits.delete(String(batchId));
}

async function npPollWaits() {
    if (!npWaits.size) {
        clearInterval(npWaitPoller);
        npWaitPoller = null;
        return;
    }
    if (npWaitPolling) return;
    npWaitPolling = true;
    const asked = [...npWaits];
    let batches = null;
    try {
        const params = new URLSearchParams();
        // watching: the server keeps the batch until its last song was seen here
        asked.forEach(([id]) => { params.append('batch_ids', id); params.append('watching', id); });
        const response = await fetch(`/api/download_status/batch?${params}`, { cache: 'no-store' });
        if (response.ok) batches = (await response.json()).batches || {};
    } catch (error) {
        console.warn('Waiting for a download:', error.message);
    }
    try {
        for (const [id, wait] of asked) await npReadWait(id, wait, batches);
    } finally {
        npWaitPolling = false;
    }
}

async function npReadWait(id, wait, batches) {
    // stopped, cleared or something else put on since: the rest isn't wanted
    if (wait.last && !npQueue.includes(wait.last)) { npWaits.delete(id); return; }
    const batch = batches?.[id];
    const settle = (at, state, path, link) => {
        const row = wait.rows.find(r => r.at === at && r.state === 'waiting');
        if (row) { Object.assign(row, { state, path: path || '', link: link || null }); wait.moved = Date.now(); }
    };
    const tasks = Array.isArray(batch?.tasks) ? batch.tasks : [];
    // the ones that were there already
    (batch?.analysis_results || []).forEach(r => { if (r.found) settle(r.track_index, 'ready', r.matched_file_path, r.matched_track_id); });
    let busy = false;
    tasks.forEach(task => {
        const state = task.quarantine_entry_id ? 'quarantined' : String(task.status || '');
        if (state === 'completed') settle(task.track_index, 'ready', task.final_file_path);
        else if (NP_QUEUE_PREFETCH_TERMINAL.has(state)) settle(task.track_index, 'gone');
        else busy = true;
    });
    // a server that doesn't answer says nothing about the download
    if (batches) wait.lost = batch ? 0 : wait.lost + 1;
    const waiting = wait.rows.filter(row => row.state === 'waiting');
    // the server forgot the download, so it's over: the library says what came of it
    if (wait.lost > 3) waiting.forEach(row => { row.state = 'ready'; });
    else if (Date.now() - wait.moved > NP_WAIT_LIMIT ||
        (['complete', 'error', 'cancelled'].includes(batch?.phase) && !busy)) waiting.forEach(row => { row.state = 'gone'; });

    // a song waits for the ones before it
    const ready = [];
    let given = wait.given;
    for (; given < wait.rows.length && wait.rows[given].state !== 'waiting'; given++) {
        if (wait.rows[given].state === 'ready') ready.push(wait.rows[given]);
    }
    const songs = ready.length ? await npWaitSongs(ready) : [];
    if (npWaits.get(id) !== wait) return;   // taken back meanwhile
    wait.given = given;
    if (songs.length) npGiveWaited(wait, songs);
    if (given < wait.rows.length) return;
    npWaits.delete(id);
    if (!wait.last && batch?.phase !== 'cancelled') showToast(`Couldn't get ${wait.name}, so there's nothing to play`, 'warning');
}

// player rows for songs that came in: the library's own where it knows the
// file already, else the file itself
async function npWaitSongs(ready) {
    const facts = ready.map(({ track, path, link }) => {
        const artists = (Array.isArray(track.artists) ? track.artists : [])
            .map(a => (typeof a === 'object' ? a?.name : a)).filter(Boolean);
        const album = typeof track.album === 'object' ? track.album : null;
        return {
            title: track.title || track.name || '',
            artist: track.artist || track.artist_name || artists[0] || '',
            album: album ? album.name || album.title || '' : track.album || '',
            image_url: track.image_url || album?.images?.[0]?.url || album?.image_url || null,
            path,
            ...(link ? { library_track_id: link } : {}),
        };
    });
    const known = facts.filter(f => f.title && f.artist);
    let rows = [];
    try {
        const response = await fetch('/api/discover/resolve-playable', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ tracks: known.map(({ path, ...song }) => song) }),
        });
        rows = (await response.json()).queue_tracks || [];
    } catch (error) {
        console.warn('Looking up downloaded songs failed:', error.message);
    }
    const file = p => String(p || '').split(/[\\/]/).pop();
    return facts.map(fact => {
        const row = rows[known.indexOf(fact)];
        const { path, library_track_id, ...song } = fact;
        // a song of the same name in the library isn't this one
        if (row?.file_path && (library_track_id || !path || file(row.file_path) === file(path))) return row;
        return path ? { ...song, file_path: path, is_library: true } : null;
    }).filter(Boolean);
}

function npGiveWaited(wait, songs) {
    const rows = npPrepareQueueTracks(songs);
    const at = npQueue.length;
    const first = !wait.last;
    // paused stays paused, unless it was asked to play. a queue that ran out goes on
    const start = !isPlaying && !npLoadingQueueItem &&
        (!currentTrack || audioPlayer?.ended || (first && !wait.queue));
    wait.last = rows[rows.length - 1];
    npQueue.push(...rows);
    renderNpQueue();
    updateNpPrevNextButtons();
    if (start) {
        if (!at) npSetPlayContext(wait.name);
        playQueueItem(at);
    } else if (first) {
        showToast(`${wait.name} is ready and in the queue`, 'success');
    }
}

// where the queue goes next: options for playQueueItem, or null at its end
function npNextUp() {
    if (npShuffleOn) return npShuffleNext();
    if (npQueueIndex < npQueue.length - 1) return { index: npQueueIndex + 1 };
    return npQueue.length && npRepeatMode === 'all' ? { index: 0 } : null;
}

function npQueueHasNext() {
    return npNextUp() !== null;
}

// the songs shuffle hasn't played yet this round
function npShuffleLeft() {
    const played = new Set(npPlayed.filter(p => p.round === npShuffleRound).map(p => p.track));
    return npQueue.filter(track => !played.has(track));
}

// the nearest song that played before this one (-1) or after it (1) and is
// still in the queue: its place in npPlayed, or -1
function npPlayedStep(step) {
    for (let at = npPlayedAt + step; at >= 0 && at < npPlayed.length; at += step) {
        if (npQueue.includes(npPlayed[at].track)) return at;
    }
    return -1;
}

// where shuffle goes next: a song asked for with "play next", back to the song
// Previous came from, else a random one that hasn't played yet. null when they
// all have, unless repeat all starts another round. the same answer until
// something plays or the queue changes
function npShuffleNext(repeat = npRepeatMode === 'all') {
    npShuffleAsked = npShuffleAsked.filter(track => npQueue.includes(track));
    if (npShuffleAsked.length) return { index: npQueue.indexOf(npShuffleAsked[0]) };
    const ahead = npPlayedStep(1);
    if (ahead >= 0) return { index: npQueue.indexOf(npPlayed[ahead].track), playedAt: ahead };
    let left = npShuffleLeft();
    if (!left.length && repeat) left = npQueue.filter(track => track !== npPlayed[npPlayedAt]?.track);
    if (!left.length) return null;
    if (!left.includes(npShufflePick)) npShufflePick = left[Math.floor(Math.random() * left.length)];
    return { index: npQueue.indexOf(npShufflePick) };
}

// "play next" means it, shuffle or not
function npAskNext(track) {
    npShuffleAsked = [track, ...npShuffleAsked.filter(t => t !== track)];
}

// remember that a song started. at is set when Previous or Next walked to it
// along what already played
function npNotePlayed(track, at = -1) {
    npShuffleAsked = npShuffleAsked.filter(t => t !== track);
    if (npShufflePick === track) npShufflePick = null;
    if (at >= 0) { npPlayedAt = at; return; }
    // every song has played and another one starts: that's a new round
    if (npShuffleOn && !npShuffleLeft().length) npShuffleRound++;
    if (npPlayed[npPlayedAt]?.track === track) {
        npPlayed[npPlayedAt].round = npShuffleRound;
        return;
    }
    npPlayedAt++;
    npPlayed.splice(npPlayedAt, 0, { track, round: npShuffleRound });
}

// Radio endpoints read the native catalogue; player `id` can be a server id.
function npRadioTrackId(track) {
    return track && (track.lib2_track_id || track.id) || null;
}

// the songs still to come
function npSongsLeft() {
    return npShuffleOn ? npShuffleLeft().length : npQueue.length - 1 - npQueueIndex;
}

// radio goes on adding while a few songs are left: no silence between batches,
// and "next" and crossfade have a song to work with
const NP_KEEP_AHEAD = 3;
function npTopUpQueue() {
    // repeat goes round the queue; an endless shuffle never comes to its end
    if (npSongsLeft() >= NP_KEEP_AHEAD || (npRepeatMode !== 'off' && !npMore)) return;
    if (npCanGrow()) npGrowQueue({ quiet: true });
}

// whether more songs can come after the last one: a shuffle over a whole
// library view, or the radio
function npCanGrow() {
    return Boolean(npMore || (npRadioMode && npRadioTrackId(currentTrack)));
}

function npGrowQueue(options) {
    return npMore ? npFetchMoreSongs(options) : npFetchRadioTracks(options);
}

function npEnsureCurrentTrackInQueue() {
    if (!currentTrack || !currentTrack.is_library || npQueue.length > 0) return;
    npQueue.push({
        title: currentTrack.title,
        artist: currentTrack.artist,
        album: currentTrack.album,
        file_path: currentTrack.filename || currentTrack.file_path,
        filename: currentTrack.filename || currentTrack.file_path,
        is_library: true,
        image_url: currentTrack.image_url,
        id: currentTrack.id,
        lib2_track_id: currentTrack.lib2_track_id || null,
        lib2_album_id: currentTrack.lib2_album_id || null,
        lib2_artist_id: currentTrack.lib2_artist_id || null,
        server_track_id: currentTrack.server_track_id || null,
        legacy_track_id: currentTrack.legacy_track_id || null,
        artist_id: currentTrack.artist_id,
        album_id: currentTrack.album_id,
        bitrate: currentTrack.bitrate,
        sample_rate: currentTrack.sample_rate
    });
    npQueueIndex = 0;
    npNotePlayed(npQueue[0]);
    renderNpQueue();
    updateNpPrevNextButtons();
}

function npSetRadioMode(enabled, options = {}) {
    const { toast = true, fetchIfNeeded = false } = options;
    npRadioMode = Boolean(enabled);
    npRadioFrom = npRadioMode ? npRadioTrackId(currentTrack) : null;
    // the radio is what goes on from here, not the shuffle
    if (npRadioMode) npMore = null;
    const radioBtn = document.getElementById('np-radio-btn');
    if (radioBtn) {
        radioBtn.classList.toggle('active', npRadioMode);
        radioBtn.setAttribute('aria-pressed', npRadioMode ? 'true' : 'false');
        radioBtn.title = npRadioMode
            ? 'Radio mode on - similar tracks will auto-queue'
            : 'Radio mode - auto-add similar tracks';
    }
    if (toast) {
        // Radio seeds from the current track's LIBRARY id — a streamed
        // (non-library) track has none, so promising auto-queue would be a
        // lie. Mode stays armed either way: it engages on the next library
        // track that plays.
        if (npRadioMode && currentTrack && !npRadioTrackId(currentTrack)) {
            showToast('Radio armed - it kicks in when a library track plays', 'info');
        } else {
            showToast(npRadioMode ? 'Radio mode on - similar tracks will auto-queue' : 'Radio mode off', 'success');
        }
    }
    // Context label: only set the generic "Radio" if a more specific one (e.g.
    // "<Artist> Radio") wasn't already set by the caller.
    if (npRadioMode) {
        if (!npPlayContext || !/radio/i.test(npPlayContext)) npSetPlayContext('Radio');
    } else if (/radio/i.test(npPlayContext)) {
        npSetPlayContext('');
    }
    if (npRadioMode && fetchIfNeeded && npRadioTrackId(currentTrack) && !npLoadingQueueItem) {
        npEnsureCurrentTrackInQueue();
        if (!npQueueHasNext()) npFetchRadioTracks();
        else npTopUpQueue();
    }
}

function initExpandedPlayer() {
    const closeBtn = document.getElementById('np-close-btn');
    const overlay = document.getElementById('np-modal-overlay');
    const playBtn = document.getElementById('np-play-btn');
    const stopBtn = document.getElementById('np-stop-btn');
    const shuffleBtn = document.getElementById('np-shuffle-btn');
    const repeatBtn = document.getElementById('np-repeat-btn');
    const muteBtn = document.getElementById('np-mute-btn');
    const npProgressBar = document.getElementById('np-progress-bar');
    const npVolumeSlider = document.getElementById('np-volume-slider');

    if (!overlay) return;

    // Close handlers
    closeBtn.addEventListener('click', closeNowPlayingModal);
    overlay.addEventListener('click', (e) => { if (e.target === overlay) closeNowPlayingModal(); });

    // Control handlers
    playBtn.addEventListener('click', () => { togglePlayback(); });
    stopBtn.addEventListener('click', async () => { await handleStop(); closeNowPlayingModal(); });

    // Click album art → toggle the music-synced visualizer takeover
    const artContainer = document.getElementById('np-album-art-container');
    if (artContainer) {
        artContainer.addEventListener('click', () => {
            const on = artContainer.classList.toggle('viz-on');
            // restart, so the loop picks up the bars that were just built
            if (on) { npBuildArtViz(); npInitVisualizer(); npStopVisualizerLoop(); npStartVisualizerLoop(); }
        });
    }

    // Sleep timer — cycles off → 15 → 30 → 60 min → off
    const sleepBtn = document.getElementById('np-sleep-btn');
    if (sleepBtn) sleepBtn.addEventListener('click', npCycleSleepTimer);

    // Crossfade toggle (real dual-audio crossfade for library tracks)
    const xfadeBtn = document.getElementById('np-crossfade-btn');
    if (xfadeBtn) {
        try { npCrossfadeOn = localStorage.getItem('soulsync-crossfade') === '1'; } catch (e) {}
        xfadeBtn.classList.toggle('active', npCrossfadeOn);
        xfadeBtn.addEventListener('click', () => {
            npCrossfadeOn = !npCrossfadeOn;
            xfadeBtn.classList.toggle('active', npCrossfadeOn);
            try { localStorage.setItem('soulsync-crossfade', npCrossfadeOn ? '1' : '0'); } catch (e) {}
        });
    }

    shuffleBtn.addEventListener('click', handleNpShuffle);
    repeatBtn.addEventListener('click', handleNpRepeat);
    muteBtn.addEventListener('click', handleNpMuteToggle);

    // Progress bar (mouse)
    npProgressBar.addEventListener('input', handleNpProgressBarChange);
    npProgressBar.addEventListener('mousedown', () => { npProgressBar.dataset.seeking = 'true'; });
    npProgressBar.addEventListener('mouseup', () => { delete npProgressBar.dataset.seeking; });

    // Seek hover tooltip — shows the timestamp the cursor is over.
    const npSeekTip = document.getElementById('np-seek-tip');
    if (npSeekTip) {
        npProgressBar.addEventListener('mousemove', (e) => {
            if (!audioPlayer || !isFinite(audioPlayer.duration) || audioPlayer.duration <= 0) {
                npSeekTip.classList.remove('visible');
                return;
            }
            const rect = npProgressBar.getBoundingClientRect();
            const frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
            npSeekTip.textContent = formatTime(frac * audioPlayer.duration);
            npSeekTip.style.left = (frac * 100) + '%';
            npSeekTip.classList.add('visible');
        });
        npProgressBar.addEventListener('mouseleave', () => npSeekTip.classList.remove('visible'));
    }

    // Progress bar (touch)
    npProgressBar.addEventListener('touchstart', () => { npProgressBar.dataset.seeking = 'true'; }, { passive: true });
    npProgressBar.addEventListener('touchmove', (e) => {
        const touch = e.touches[0];
        const rect = npProgressBar.getBoundingClientRect();
        const pct = Math.max(0, Math.min(100, ((touch.clientX - rect.left) / rect.width) * 100));
        npProgressBar.value = pct;
        npProgressBar.dispatchEvent(new Event('input'));
    }, { passive: true });
    npProgressBar.addEventListener('touchend', () => { delete npProgressBar.dataset.seeking; }, { passive: true });

    // Volume slider
    npVolumeSlider.addEventListener('input', handleNpVolumeChange);

    // Keyboard shortcuts (global)
    document.addEventListener('keydown', handlePlayerKeyboardShortcuts);
    document.addEventListener('click', npNoteClickedControl, true);

    // Make sidebar media player clickable to open modal
    const mediaPlayer = document.getElementById('media-player');
    if (mediaPlayer) {
        mediaPlayer.style.cursor = 'pointer';
        mediaPlayer.addEventListener('click', (e) => {
            // Don't open modal when clicking controls (let expand-hint through)
            if (e.target.closest('.play-button, .stop-button, .volume-slider, .volume-control, .progress-bar, .volume-icon, .mini-nav-btn') && !e.target.closest('.expand-hint')) return;
            if (currentTrack) openNowPlayingModal();
        });
    }

    // Prev / Next buttons
    const prevBtn = document.getElementById('np-prev-btn');
    const nextBtn = document.getElementById('np-next-btn');
    if (prevBtn) prevBtn.addEventListener('click', () => { playPreviousInQueue(); });
    if (nextBtn) nextBtn.addEventListener('click', () => { playNextInQueue(); });

    // Queue panel toggle + clear
    const queueToggle = document.getElementById('np-queue-toggle');
    if (queueToggle) {
        queueToggle.addEventListener('click', () => {
            const body = document.getElementById('np-queue-body');
            if (body) body.classList.toggle('hidden');
            queueToggle.classList.toggle('active');
        });
    }
    const queueClearBtn = document.getElementById('np-queue-clear');
    if (queueClearBtn) queueClearBtn.addEventListener('click', () => { clearQueue(); });

    const autoDownloadBtn = document.getElementById('np-autodownload-btn');
    if (autoDownloadBtn) {
        autoDownloadBtn.classList.toggle('active', npAutoDownloadQueue);
        autoDownloadBtn.setAttribute('aria-pressed', npAutoDownloadQueue ? 'true' : 'false');
        autoDownloadBtn.addEventListener('click', () => {
            npAutoDownloadQueue = !npAutoDownloadQueue;
            autoDownloadBtn.classList.toggle('active', npAutoDownloadQueue);
            autoDownloadBtn.setAttribute('aria-pressed', npAutoDownloadQueue ? 'true' : 'false');
            try { localStorage.setItem(npAutoDownloadStorageKey(), npAutoDownloadQueue ? '1' : '0'); } catch (_) {}
            showToast(npAutoDownloadQueue ? 'Queue auto-download enabled' : 'Queue auto-download disabled', 'info');
            if (npAutoDownloadQueue) npScheduleQueuePrefetch();
        });
    }

    // Radio mode button
    const radioBtn = document.getElementById('np-radio-btn');
    if (radioBtn) {
        radioBtn.addEventListener('click', () => {
            npSetRadioMode(!npRadioMode, { fetchIfNeeded: true });
        });
    }
    // Action link (Go to Artist)
    const gotoArtistBtn = document.getElementById('np-goto-artist');
    if (gotoArtistBtn) {
        gotoArtistBtn.style.textDecoration = 'none';
        gotoArtistBtn.style.color = 'inherit';
    }
    // Buffering state listeners on audioPlayer
    if (audioPlayer) {
        audioPlayer.addEventListener('waiting', () => {
            const ring = document.getElementById('np-buffering-ring');
            if (ring) ring.classList.remove('hidden');
        });
        audioPlayer.addEventListener('canplay', () => {
            const ring = document.getElementById('np-buffering-ring');
            if (ring) ring.classList.add('hidden');
        });
        audioPlayer.addEventListener('playing', () => {
            const ring = document.getElementById('np-buffering-ring');
            if (ring) ring.classList.add('hidden');
        });
    }

    // Init Media Session API
    initMediaSession();
}

function openNowPlayingModal() {
    const overlay = document.getElementById('np-modal-overlay');
    if (!overlay) return;
    npModalOpen = true;
    overlay.classList.remove('hidden');
    document.body.style.overflow = 'hidden';
    // Suppress the floating bottom chrome (global search bar, FAB buttons)
    // so it can't sit over the immersive player's transport controls.
    document.body.classList.add('np-modal-open');
    syncExpandedPlayerUI();
    // Bind lyrics toggle (idempotent — only attaches once). Lyrics
    // fetch fires from setTrackInfo so by the time the modal opens
    // the panel is usually already populated.
    _npLyricsInit();
    // Start visualizer if already playing
    if (isPlaying) { npInitVisualizer(); npStartVisualizerLoop(); }
}

function closeNowPlayingModal() {
    const overlay = document.getElementById('np-modal-overlay');
    if (!overlay) return;
    npModalOpen = false;
    overlay.classList.add('hidden');
    document.body.style.overflow = '';
    document.body.classList.remove('np-modal-open');
    npStopVisualizerLoop();
}

function syncExpandedPlayerUI() {
    if (!npModalOpen) return;

    // Track info
    updateNpTrackInfo();

    // Play state
    updateNpPlayButton();

    // Progress
    updateNpProgress();

    // Volume
    const sidebarVol = document.getElementById('volume-slider');
    const npVol = document.getElementById('np-volume-slider');
    const npVolFill = document.getElementById('np-volume-fill');
    if (sidebarVol && npVol) {
        npVol.value = sidebarVol.value;
        if (npVolFill) npVolFill.style.width = sidebarVol.value + '%';
    }

    // Visualizer
    const viz = document.getElementById('np-visualizer');
    if (viz) viz.classList.toggle('playing', isPlaying);

    // Album-art scale-on-play (Phase A restyle — CSS keys off .np-modal.playing)
    const npModalEl = document.querySelector('.np-modal');
    if (npModalEl) npModalEl.classList.toggle('playing', isPlaying);

    // Queue
    renderNpQueue();
    updateNpPrevNextButtons();
}

// a library track: played from the library, with its db ids. streams and
// queued downloads have nothing an issue could point at.
// an issue names its item by Library v2 id here (api/issues snapshots lib2):
// a player row's `id` is a server/legacy id, so only its lib2 id can report
function npIsReportableTrack(track) {
    return !!(track && track.is_library && track.lib2_track_id != null && track.lib2_track_id !== '');
}

function updateNpTrackInfo() {
    const titleEl = document.getElementById('np-track-title');
    const artistEl = document.getElementById('np-artist-name');
    const albumEl = document.getElementById('np-album-name');
    const artImg = document.getElementById('np-album-art');
    const artPlaceholder = document.getElementById('np-album-art-placeholder');
    const badgesEl = document.getElementById('np-format-badges');
    const actionBtns = document.getElementById('np-action-buttons');

    if (!titleEl) return;

    // Sidebar album art
    const sidebarArt = document.getElementById('sidebar-album-art');

    if (currentTrack) {
        // Track text transition animation
        const textEls = [titleEl, artistEl, albumEl];
        const oldTitle = titleEl.textContent;
        const newTitle = currentTrack.title || 'Unknown Track';
        const trackChanged = oldTitle !== newTitle && oldTitle !== 'No track';

        titleEl.textContent = newTitle;
        artistEl.textContent = currentTrack.artist || 'Unknown Artist';
        albumEl.textContent = currentTrack.album || 'Unknown Album';

        if (trackChanged) {
            textEls.forEach(el => {
                el.classList.remove('np-text-transition');
                void el.offsetWidth; // force reflow
                el.classList.add('np-text-transition');
            });
        }

        // Album art (modal + sidebar) + ambient glow extraction
        const artUrl = getNpAlbumArtUrl();
        if (artUrl && artImg) {
            // Only set crossOrigin for external URLs — local paths break with CORS headers
            if (artUrl.startsWith('http')) {
                artImg.crossOrigin = 'anonymous';
            } else {
                artImg.removeAttribute('crossOrigin');
            }
            artImg.src = artUrl;
            artImg.classList.remove('hidden');
            artImg.onerror = () => { artImg.classList.add('hidden'); npResetAmbientGlow(); };
            artImg.onload = () => { npExtractAmbientColor(artImg); };
        } else if (artImg) {
            artImg.classList.add('hidden');
            npResetAmbientGlow();
        }
        if (sidebarArt) {
            if (artUrl) {
                sidebarArt.src = artUrl;
                sidebarArt.style.display = '';
                sidebarArt.onerror = () => { sidebarArt.src = '/static/trans2.png'; };
            } else {
                sidebarArt.src = '/static/trans2.png';
            }
        }

        // Format badges (richer: include bitrate/sample_rate)
        if (badgesEl) {
            badgesEl.innerHTML = '';
            const filename = currentTrack.filename || '';
            const elsewhere = npElsewhereLabel(currentTrack);
            if (elsewhere) {
                const badge = document.createElement('span');
                badge.className = 'np-format-badge preview';
                badge.textContent = elsewhere;
                badgesEl.appendChild(badge);
            } else if (filename) {
                const ext = getFileExtension(filename);
                if (ext) {
                    let label = ext.toUpperCase();
                    if (currentTrack.sample_rate) {
                        const khz = (currentTrack.sample_rate / 1000);
                        label += ' ' + (khz % 1 === 0 ? khz.toFixed(0) : khz.toFixed(1)) + 'kHz';
                    }
                    const badge = document.createElement('span');
                    badge.className = 'np-format-badge' + (ext === 'flac' ? ' flac' : '');
                    badge.textContent = label;
                    badgesEl.appendChild(badge);
                }
                if (currentTrack.bitrate) {
                    const brBadge = document.createElement('span');
                    brBadge.className = 'np-format-badge';
                    brBadge.textContent = currentTrack.bitrate + 'k';
                    badgesEl.appendChild(brBadge);
                }
            }
        }

        // Action buttons visibility. the row shows for a track with a library
        // artist OR one that can go on a playlist (a stream has no artist_id)
        const npPlaylistTrack = npAddToPlaylistTrack(currentTrack);
        if (actionBtns) {
            const hasArtist = currentTrack.artist_id;
            actionBtns.classList.toggle('hidden', !hasArtist && !npPlaylistTrack);
            const gotoArtist = document.getElementById('np-goto-artist');
            if (gotoArtist) gotoArtist.classList.toggle('hidden', !hasArtist);
        }
        const getBtn = document.getElementById('np-get-it');
        if (getBtn) {
            getBtn.classList.toggle('hidden', !currentTrack.not_owned || !npMayGetMusic());
            getBtn.disabled = npMissing.get(currentTrack.missing_row)?.asked || false;
            if (!getBtn._npGetAttached) {
                getBtn.addEventListener('click', () => void npGetMissingSong(currentTrack, getBtn));
                getBtn._npGetAttached = true;
            }
        }
        const addBtn = document.getElementById('np-add-to-playlist');
        if (addBtn) {
            addBtn.classList.toggle('hidden', !npPlaylistTrack);
            if (!addBtn._npAddAttached) {
                addBtn.addEventListener('click', () => {
                    const t = npAddToPlaylistTrack(currentTrack);
                    if (!t || typeof window.openAddToPlaylist !== 'function') return;
                    window.openAddToPlaylist(t, addBtn);
                });
                addBtn._npAddAttached = true;
            }
        }
        // reporting needs a library row to point at
        const reportBtn = document.getElementById('np-report-issue');
        if (reportBtn) {
            reportBtn.classList.toggle('hidden', !npIsReportableTrack(currentTrack));
            if (!reportBtn._npReportAttached) {
                reportBtn.addEventListener('click', () => {
                    const t = currentTrack;
                    if (!npIsReportableTrack(t) || typeof window.showReportIssueModal !== 'function') return;
                    try { closeNowPlayingModal(); } catch (e) { /* the report opens either way */ }
                    window.showReportIssueModal('track', t.lib2_track_id, t.title || 'Track', t.artist || '', t.album || '');
                });
                reportBtn._npReportAttached = true;
            }
        }

        npNoteRecentlyPlayed(npRadioTrackId(currentTrack));
    } else {
        titleEl.textContent = 'No track';
        artistEl.textContent = 'Unknown Artist';
        albumEl.textContent = 'Unknown Album';
        if (artImg) artImg.classList.add('hidden');
        if (sidebarArt) sidebarArt.src = '/static/trans2.png';
        if (badgesEl) badgesEl.innerHTML = '';
        if (actionBtns) actionBtns.classList.add('hidden');
        npResetAmbientGlow();
    }
}

function npExtractAmbientColor(imgEl) {
    try {
        const canvas = document.createElement('canvas');
        const ctx = canvas.getContext('2d');
        canvas.width = 64;
        canvas.height = 64;
        ctx.drawImage(imgEl, 0, 0, 64, 64);
        const data = ctx.getImageData(0, 0, 64, 64).data;

        // Dominant VIBRANT color, not a flat average (averaging muddies to
        // grey-brown). Bin colors into a coarse 4-bit-per-channel histogram,
        // weight each bin by saturation² × pixel-count so a punchy accent in
        // the cover wins over a large dull background. Apple-Music-style.
        const bins = new Map();
        for (let i = 0; i < data.length; i += 16) { // sample every 4th pixel
            const r = data[i], g = data[i + 1], b = data[i + 2], a = data[i + 3];
            if (a < 128) continue;
            const max = Math.max(r, g, b), min = Math.min(r, g, b);
            const brightness = (r + g + b) / 3;
            if (brightness < 24 || brightness > 240) continue; // skip near-black/white
            const sat = max === 0 ? 0 : (max - min) / max; // 0..1
            const key = ((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4);
            const weight = (0.15 + sat * sat) ; // floor so greys still count a little
            const bin = bins.get(key);
            if (bin) { bin.r += r; bin.g += g; bin.b += b; bin.n++; bin.w += weight; }
            else bins.set(key, { r, g, b, n: 1, w: weight });
        }
        let best = null, bestScore = -1;
        for (const bin of bins.values()) {
            const score = bin.w; // saturation-weighted population
            if (score > bestScore) { bestScore = score; best = bin; }
        }
        if (best) {
            let r = Math.round(best.r / best.n);
            let g = Math.round(best.g / best.n);
            let b = Math.round(best.b / best.n);
            // Nudge toward vivid: lift saturation/brightness a touch so the
            // glow reads as a color, not a wash.
            [r, g, b] = npPunchUpColor(r, g, b);
            // a real second color from the same cover, so the theater's
            // accent belongs to the art instead of a channel swap of the first
            const [r2, g2, b2] = npPunchUpColor(...npPickAccentColor(Array.from(bins.values()), best));
            // the mini player wears the same colors as the theater
            for (const el of [document.querySelector('.np-modal'), document.getElementById('media-player')]) {
                if (!el) continue;
                el.style.setProperty('--np-ambient-r', r);
                el.style.setProperty('--np-ambient-g', g);
                el.style.setProperty('--np-ambient-b', b);
                el.style.setProperty('--np-ambient2-r', r2);
                el.style.setProperty('--np-ambient2-g', g2);
                el.style.setProperty('--np-ambient2-b', b2);
            }
        }
    } catch (e) {
        // Cross-origin or canvas error — ignore silently
    }
}

// Hue of an rgb color in degrees, or -1 for a grey. Pure.
function npHue(r, g, b) {
    const max = Math.max(r, g, b), min = Math.min(r, g, b);
    const d = max - min;
    if (d < 12) return -1;
    let h;
    if (max === r) h = ((g - b) / d) % 6;
    else if (max === g) h = (b - r) / d + 2;
    else h = (r - g) / d + 4;
    h *= 60;
    return h < 0 ? h + 360 : h;
}

// Second color for the theater: the strongest bin whose hue sits clearly away
// from the main one (and still carries a real share of the cover). A cover
// with one color gets a close neighbour of it instead, lighter, so the accent
// is in harmony with the art, never a random channel swap. Pure.
function npPickAccentColor(bins, best) {
    const avg = (bin) => [bin.r / bin.n, bin.g / bin.n, bin.b / bin.n];
    const [br, bg, bb] = avg(best);
    const h0 = npHue(br, bg, bb);
    let pick = null, pickScore = -1;
    for (const bin of bins) {
        if (bin === best || bin.w < best.w * 0.12) continue;
        const [r, g, b] = avg(bin);
        const h = npHue(r, g, b);
        if (h < 0 || h0 < 0) continue;
        const dh = Math.min(Math.abs(h - h0), 360 - Math.abs(h - h0));
        if (dh < 40) continue;
        if (bin.w > pickScore) { pickScore = bin.w; pick = [r, g, b]; }
    }
    if (pick) return pick.map(Math.round);
    // analogous fallback: rotate the hue ~35 degrees and lift it a little
    const t = (35 / 360) * 2 * Math.PI;
    const cos = Math.cos(t), sin = Math.sin(t);
    const k = (1 - cos) / 3, q = Math.sqrt(1 / 3) * sin;
    const rot = [
        br * (cos + k) + bg * (k - q) + bb * (k + q),
        br * (k + q) + bg * (cos + k) + bb * (k - q),
        br * (k - q) + bg * (k + q) + bb * (cos + k),
    ];
    return rot.map((v) => Math.max(0, Math.min(255, Math.round(v * 1.12 + 10))));
}

// Lift a color toward vividness for the ambient glow (boost saturation,
// floor brightness) without fully desaturating dark/pastel covers.
function npPunchUpColor(r, g, b) {
    const max = Math.max(r, g, b), min = Math.min(r, g, b);
    if (max === min) return [r, g, b]; // grey — leave it
    // Pull each channel away from the mid to boost perceived saturation ~1.3x.
    const mid = (max + min) / 2;
    const boost = 1.3;
    let nr = Math.round(mid + (r - mid) * boost);
    let ng = Math.round(mid + (g - mid) * boost);
    let nb = Math.round(mid + (b - mid) * boost);
    // Floor overall brightness so very dark covers still glow.
    const bright = (nr + ng + nb) / 3;
    if (bright < 70) { const lift = 70 / Math.max(bright, 1); nr *= lift; ng *= lift; nb *= lift; }
    const clamp = v => Math.max(0, Math.min(255, Math.round(v)));
    return [clamp(nr), clamp(ng), clamp(nb)];
}

// ── Crossfade engine (library tracks only) ──
// EXPERIMENTAL. Real crossfade needs two tracks playing at once; /stream/audio
// only serves the ONE current track (single global stream_state), so we use a
// dedicated /stream/library-audio endpoint + a second <audio> to play the NEXT
// library track and ramp volumes. Streamed (non-library) tracks can't crossfade
// and fall back to the normal hard cut.
//
// Duration: the player theater (media-player-v2.js) exposes a duration picker;
// the setting lives in localStorage so the modal and mini player always agree.
function npCrossfadeSeconds() {
    const allowed = [0, 2, 4, 6, 10, 15];
    let v = 6;
    try {
        v = parseInt(localStorage.getItem('soulsync-npv2-crossfade-secs') || '6', 10);
    } catch (e) { /* storage unavailable — keep default */ }
    return allowed.indexOf(v) >= 0 ? v : 6;
}
let npXfadeAudio = null;
let npXfadeActive = false;
let npXfadeTimer = null;
let npXfadeMainVol = null;   // main-player volume to restore if a crossfade is aborted
// The second audio while the main player catches up to it after a fade. It
// keeps playing until the main player is at the same spot, so the handoff is
// heard as nothing at all instead of the song starting over.
let npXfadeHandoff = null;

function npStopHandoff(xa) {
    if (!xa) return;
    if (npXfadeHandoff === xa) npXfadeHandoff = null;
    try { xa.pause(); } catch (_) {}
    xa.src = '';
    xa.volume = 0;
}

// Abort an in-flight crossfade (manual skip / stop during the fade). Restores
// the main player's volume and tears down the second audio element. Safe to
// call when no crossfade is active (no-op).
function npCancelCrossfade() {
    if (npXfadeTimer) { clearInterval(npXfadeTimer); npXfadeTimer = null; }
    if (npXfadeAudio) { try { npXfadeAudio.pause(); } catch (_) {} npXfadeAudio.src = ''; npXfadeAudio.volume = 0; npXfadeAudio = null; }
    // A skip while the main player was still catching up: the handed-off
    // audio would otherwise play on underneath the new track.
    if (npXfadeHandoff) npStopHandoff(npXfadeHandoff);
    if (npXfadeActive && audioPlayer && npXfadeMainVol !== null) {
        audioPlayer.volume = npXfadeMainVol; // undo any partial fade-down
    }
    npXfadeActive = false;
    npXfadeMainVol = null;
}

function npCrossfadeTick() {
    if (!npCrossfadeOn || npXfadeActive || npRepeatMode === 'one') return;
    // "Sleep at end of track" means stop at the end of THIS track — don't
    // start fading the next one in underneath the sleep.
    if (typeof npSleepEndOfTrack !== 'undefined' && npSleepEndOfTrack) return;
    if (!audioPlayer || !audioPlayer.duration || !isFinite(audioPlayer.duration)) return;
    const remaining = audioPlayer.duration - audioPlayer.currentTime;
    const xfSecs = npCrossfadeSeconds();
    if (xfSecs <= 0 || remaining > xfSecs || remaining <= 0.2) return;

    // whatever really plays next, shuffled or not. one song going round is cut
    const to = npNextUp();
    const next = to && to.index !== npQueueIndex ? npQueue[to.index] : null;
    if (!next) return;
    // a file here, or a song that isn't in the library and was found already
    const url = next.is_library && next.file_path ? npFadeUrl(next) : npMissing.get(next)?.found?.url;
    if (url) npStartCrossfade(next, to.playedAt, url);
}

function npFadeUrl(next) {
    // Pass the server song id so a streamed (un-mounted) Navidrome track can
    // crossfade-preload via the server stream API too (#809), and the catalogue
    // id so a queue saved before the files moved fades into the right file.
    const ids = (next.id ? `&track_id=${encodeURIComponent(next.id)}` : '') +
        (next.lib2_track_id ? `&lib2_track_id=${encodeURIComponent(next.lib2_track_id)}` : '');
    return `/stream/library-audio?path=${encodeURIComponent(next.file_path)}${ids}&t=${Date.now()}`;
}

function npStartCrossfade(next, playedAt, url) {
    npXfadeActive = true;
    const xa = document.getElementById('audio-player-xfade');
    if (!xa) { npXfadeActive = false; return; }
    npXfadeAudio = xa;

    const targetVol = audioPlayer.volume; // fade the new track up to current level
    npXfadeMainVol = targetVol;            // remember to restore on abort
    xa.src = url;
    xa.volume = 0;
    if (typeof npv2LevelFade === 'function') npv2LevelFade(xa, next);
    xa.play().then(() => {
        const fadeMs = npCrossfadeSeconds() * 1000;
        const step = 60; // ms between volume steps
        const steps = Math.max(1, Math.floor(fadeMs / step));
        let n = 0;
        const startOutVol = audioPlayer.volume;
        npXfadeTimer = setInterval(() => {
            // A manual skip/stop may have cancelled us mid-fade.
            if (!npXfadeActive) { clearInterval(npXfadeTimer); npXfadeTimer = null; return; }
            n++;
            const t = Math.min(1, n / steps);
            audioPlayer.volume = Math.max(0, startOutVol * (1 - t));
            xa.volume = Math.min(targetVol, targetVol * t);
            if (t >= 1) {
                clearInterval(npXfadeTimer);
                npXfadeTimer = null;
                npFinishCrossfade(next, targetVol, playedAt);
            }
        }, step);
    }).catch(() => {
        // Couldn't preload (e.g. endpoint/file issue) — abort gracefully, let
        // the normal 'ended' hard-cut advance handle it.
        npXfadeActive = false;
        npXfadeAudio = null;
        npXfadeMainVol = null;
    });
}

function npFinishCrossfade(next, restoreVol, playedAt) {
    // The crossfade audio has fully faded in; promote the queue index and let
    // the normal play path take over so all the usual state (track info, art,
    // visualizer, server stream_state) is set for the now-current track.
    const xa = npXfadeAudio;
    npXfadeAudio = null;
    npXfadeActive = false;
    npXfadeMainVol = null;
    if (npXfadeTimer) { clearInterval(npXfadeTimer); npXfadeTimer = null; }
    if (audioPlayer) audioPlayer.volume = restoreVol;
    // the queue may have been moved about during the fade: where it is now
    const nextIdx = npQueue.indexOf(next);
    if (nextIdx < 0) {
        npStopHandoff(xa);
        playNextInQueue();
        return;
    }
    // The second audio keeps playing and rides along into playQueueItem: the
    // main player seeks to wherever it has got to before it starts, then it
    // stops. Stopping it here and loading from zero played the six seconds
    // you had just heard a second time, which is what "the song resets"
    // meant. Any way the load can fail, the second audio goes quiet with it.
    playQueueItem(nextIdx, { handoff: xa, playedAt }).then((result) => {
        if (!result || result.status !== 'played') npStopHandoff(xa);
    }).catch(() => npStopHandoff(xa));
}

function npResetAmbientGlow() {
    for (const el of [document.querySelector('.np-modal'), document.getElementById('media-player')]) {
        if (!el) continue;
        el.style.setProperty('--np-ambient-r', '29');
        el.style.setProperty('--np-ambient-g', '185');
        el.style.setProperty('--np-ambient-b', '84');
        el.style.setProperty('--np-ambient2-r', '29');
        el.style.setProperty('--np-ambient2-g', '140');
        el.style.setProperty('--np-ambient2-b', '185');
    }
}

function updateNpPlayButton() {
    const playIcon = document.querySelector('.np-icon-play');
    const pauseIcon = document.querySelector('.np-icon-pause');
    if (playIcon && pauseIcon) {
        playIcon.classList.toggle('hidden', isPlaying);
        pauseIcon.classList.toggle('hidden', !isPlaying);
    }

    const viz = document.getElementById('np-visualizer');
    if (viz) viz.classList.toggle('playing', isPlaying);

    // Drive Web Audio visualizer (only when modal is open to save CPU)
    if (isPlaying && npModalOpen) {
        npInitVisualizer();
        npStartVisualizerLoop();
    } else {
        npStopVisualizerLoop();
    }
}

function updateNpProgress() {
    if (!npModalOpen || !audioPlayer) return;

    const npProgressBar = document.getElementById('np-progress-bar');
    const npProgressFill = document.getElementById('np-progress-fill');
    const npCurrentTime = document.getElementById('np-current-time');
    const npTotalTime = document.getElementById('np-total-time');

    if (audioPlayer.duration) {
        const progress = (audioPlayer.currentTime / audioPlayer.duration) * 100;
        if (npProgressBar && !npProgressBar.dataset.seeking) {
            npProgressBar.value = progress;
        }
        if (npProgressFill) npProgressFill.style.width = progress + '%';
        if (npCurrentTime) npCurrentTime.textContent = formatTime(audioPlayer.currentTime);
        if (npTotalTime) npTotalTime.textContent = formatTime(audioPlayer.duration);
    } else {
        if (npProgressBar) npProgressBar.value = 0;
        if (npProgressFill) npProgressFill.style.width = '0%';
        if (npCurrentTime) npCurrentTime.textContent = '0:00';
        if (npTotalTime) npTotalTime.textContent = '0:00';
    }
}

function handleNpProgressBarChange(event) {
    if (!audioPlayer || !audioPlayer.duration) return;
    const progress = parseFloat(event.target.value);
    const newTime = (progress / 100) * audioPlayer.duration;

    try {
        audioPlayer.currentTime = newTime;
        updateMediaSessionPositionState();

        // Sync sidebar progress
        const sidebarBar = document.getElementById('progress-bar');
        const sidebarFill = document.getElementById('progress-fill');
        if (sidebarBar) sidebarBar.value = progress;
        if (sidebarFill) sidebarFill.style.width = progress + '%';

        // Sync modal progress fill
        const npFill = document.getElementById('np-progress-fill');
        if (npFill) npFill.style.width = progress + '%';

        // Update time displays
        const sidebarTime = document.getElementById('current-time');
        const npTime = document.getElementById('np-current-time');
        if (sidebarTime) sidebarTime.textContent = formatTime(newTime);
        if (npTime) npTime.textContent = formatTime(newTime);
    } catch (error) {
        console.warn('Seek failed:', error.message);
    }
}

function handleNpVolumeChange(event) {
    const volume = parseInt(event.target.value);
    if (audioPlayer) audioPlayer.volume = volume / 100;
    npPersistVolume(volume);

    // Sync sidebar volume slider
    const sidebarVol = document.getElementById('volume-slider');
    if (sidebarVol) {
        sidebarVol.value = volume;
        sidebarVol.style.setProperty('--volume-percent', volume + '%');
    }

    // Update modal volume fill
    const npFill = document.getElementById('np-volume-fill');
    if (npFill) npFill.style.width = volume + '%';

    // Update mute state
    npMuted = volume === 0;
    updateNpMuteIcon();
}

function handleNpMuteToggle() {
    const npVol = document.getElementById('np-volume-slider');
    if (!npVol) return;

    if (npMuted) {
        // Unmute — restore previous volume
        npVol.value = npPreMuteVolume;
        npVol.dispatchEvent(new Event('input'));
        npMuted = false;
    } else {
        // Mute — save current volume, set to 0
        npPreMuteVolume = parseInt(npVol.value) || 70;
        npVol.value = 0;
        npVol.dispatchEvent(new Event('input'));
        npMuted = true;
    }
    updateNpMuteIcon();
}

function updateNpMuteIcon() {
    const muteBtn = document.getElementById('np-mute-btn');
    const volIcon = muteBtn ? muteBtn.querySelector('.np-icon-vol') : null;
    const mutedIcon = muteBtn ? muteBtn.querySelector('.np-icon-muted') : null;
    if (volIcon && mutedIcon) {
        volIcon.classList.toggle('hidden', npMuted);
        mutedIcon.classList.toggle('hidden', !npMuted);
    }
    if (muteBtn) muteBtn.classList.toggle('muted', npMuted);
}

// Reflect shuffle/repeat state on BOTH the modal and mini-player buttons.
function syncShuffleRepeatUI() {
    const npShuffle = document.getElementById('np-shuffle-btn');
    const miniShuffle = document.getElementById('mini-shuffle-btn');
    if (npShuffle) npShuffle.classList.toggle('active', npShuffleOn);
    if (miniShuffle) miniShuffle.classList.toggle('active', npShuffleOn);

    const repeatOn = npRepeatMode !== 'off';
    const repeatOne = npRepeatMode === 'one';
    const npRepeat = document.getElementById('np-repeat-btn');
    const miniRepeat = document.getElementById('mini-repeat-btn');
    if (npRepeat) npRepeat.classList.toggle('active', repeatOn);
    if (miniRepeat) miniRepeat.classList.toggle('active', repeatOn);
    const npBadge = document.getElementById('np-repeat-one-badge');
    const miniBadge = document.getElementById('mini-repeat-one-badge');
    if (npBadge) npBadge.classList.toggle('hidden', !repeatOne);
    if (miniBadge) miniBadge.style.display = repeatOne ? '' : 'none';
}

function handleNpShuffle() {
    npShuffleOn = !npShuffleOn;
    if (npShuffleOn) {
        // a round of its own: only the song playing now has played in it
        npShuffleRound++;
        if (npPlayed[npPlayedAt]) npPlayed[npPlayedAt].round = npShuffleRound;
    }
    syncShuffleRepeatUI();
    updateNpPrevNextButtons();
    npUpdateUpNext();
}

function handleNpRepeat() {
    if (npRepeatMode === 'off') {
        npRepeatMode = 'all';
        if (audioPlayer) audioPlayer.loop = false;
    } else if (npRepeatMode === 'all') {
        npRepeatMode = 'one';
        if (audioPlayer) audioPlayer.loop = true;
    } else {
        npRepeatMode = 'off';
        if (audioPlayer) audioPlayer.loop = false;
    }
    syncShuffleRepeatUI();
    updateNpPrevNextButtons();
    npUpdateUpNext();
}

// ===============================
// QUEUE MANAGEMENT
// ===============================

// "Playing from" context shown above the track title (Spotify-style).
let npPlayContext = '';
function npSetPlayContext(text) {
    npPlayContext = text || '';
    const box = document.getElementById('np-play-context');
    const nameEl = document.getElementById('np-play-context-name');
    if (!box || !nameEl) return;
    if (npPlayContext) {
        nameEl.textContent = npPlayContext;
        box.classList.remove('hidden');
    } else {
        box.classList.add('hidden');
    }
}

function addToQueue(track) {
    npQueue.push(npPrepareQueueTrack(track));
    showToast('Added to queue', 'success');
    renderNpQueue();
    updateNpPrevNextButtons();
    npScheduleQueuePrefetch();
    // If nothing is currently playing, auto-play the first queued track
    if (!currentTrack) {
        playQueueItem(npQueue.length - 1);
    }
}

// Insert a track to play right after the current one (Spotify "Play next").
function playNext(track) {
    if (npQueue.length === 0 || npQueueIndex < 0) {
        // Nothing queued / playing — same as add-to-queue (which auto-plays).
        addToQueue(track);
        return;
    }
    const row = npPrepareQueueTrack(track);
    npQueue.splice(npQueueIndex + 1, 0, row);
    npAskNext(row);
    showToast('Playing next', 'success');
    renderNpQueue();
    updateNpPrevNextButtons();
    npScheduleQueuePrefetch();
}

// a whole album onto the end of the queue: one toast, one render, not one per
// track the way calling addToQueue in a loop did.
function addTracksToQueue(tracks) {
    const list = npPrepareQueueTracks((tracks || []).filter(Boolean));
    if (!list.length) return;
    const firstNew = npQueue.length;
    npQueue.push(...list);
    showToast(list.length === 1 ? 'Added to queue' : `Added ${list.length} songs to queue`, 'success');
    renderNpQueue();
    updateNpPrevNextButtons();
    npScheduleQueuePrefetch();
    // same as addToQueue: nothing playing, so start with what was just added
    if (!currentTrack) {
        playQueueItem(firstNew);
    }
}

function removeFromQueue(index) {
    if (index < 0 || index >= npQueue.length) return;
    const wasCurrentTrack = (index === npQueueIndex);
    npQueue.splice(index, 1);
    // Adjust current index
    if (npQueue.length === 0) {
        npQueueIndex = -1;
        npMore = null;
        // Current track keeps playing but queue is now empty — that's OK
    } else if (index < npQueueIndex) {
        npQueueIndex--;
    } else if (wasCurrentTrack) {
        // Removed the currently playing item
        if (npQueueIndex >= npQueue.length) {
            npQueueIndex = npQueue.length - 1;
        }
        // Play the next track at the adjusted index (under shuffle, one that
        // hasn't played yet)
        const next = (npShuffleOn && npShuffleNext()) || { index: npQueueIndex };
        playQueueItem(next.index, next);
    }
    renderNpQueue();
    npScheduleQueuePrefetch();
    updateNpPrevNextButtons();
    if (!npQueue.some(track => !track.file_path)) npStopQueuePrefetchPolling();
}

function clearQueue() {
    npQueue = [];
    npQueueIndex = -1;
    npMore = null;
    npQueuePrefetchBatchIds.clear();
    npStopQueuePrefetchPolling();
    renderNpQueue();
    updateNpPrevNextButtons();
}

function playNextInQueue() {
    if (npQueue.length === 0) {
        // Radio with an empty queue (e.g. cleared mid-session): a skip should
        // re-seed from the current track, not go dead.
        if (npRadioMode && npRadioTrackId(currentTrack) && !npLoadingQueueItem) {
            npEnsureCurrentTrackInQueue();
            npFetchRadioTracks({ advance: true });
        }
        return;
    }
    const next = npNextUp();
    if (next) {
        playQueueItem(next.index, next);
        return;
    }
    // Radio and endless shuffle: a skip at the tail of the fetched batch used to do
    // nothing (more tracks only arrived when the song ENDED naturally)
    // — fetch the next batch now and advance as soon as it lands.
    if (npCanGrow() && !npLoadingQueueItem) npGrowQueue({ advance: true });
}

function playPreviousInQueue() {
    // If more than 3 seconds in, restart current track
    if (audioPlayer && audioPlayer.currentTime > 3) {
        audioPlayer.currentTime = 0;
        if (audioPlayer.paused) audioPlayer.play();
        return;
    }
    if (npQueue.length === 0) return;
    // under shuffle, back through what really played
    const at = npShuffleOn ? npPlayedStep(-1) : -1;
    const prev = npShuffleOn ? npQueue.indexOf(npPlayed[at]?.track) : npQueueIndex - 1;
    if (prev < 0) {
        // At start — restart current track
        if (audioPlayer) {
            audioPlayer.currentTime = 0;
            if (audioPlayer.paused) audioPlayer.play();
        }
        return;
    }
    playQueueItem(prev, { playedAt: at });
}

// ===============================
// SONGS THAT AREN'T IN THE LIBRARY
// ===============================

// a missing queue song with auto-download off was skipped. the server finds
// it (core/player/missing_songs.py): the whole song, or deezer's 30 second
// clip. queue row -> { at, looking, found, asked }
let npMissing = new WeakMap();
const NP_MISSING_WAIT = 25000;          // a song nobody finds by then is skipped
const NP_MISSING_KEEP = 10 * 60 * 1000; // what was found may have moved on after this
const NP_MISSING_RETRY = 15000;         // no answer at all: when to ask again early

// { url, clip, image_url }, or null: nowhere, turned off, or not for this profile
function npFindMissingSong(track) {
    const had = npMissing.get(track);
    if (had?.looking && Date.now() - had.at < NP_MISSING_KEEP) return had.looking;
    const entry = { at: Date.now(), found: null, asked: had?.asked || false };
    const giveUp = new AbortController();
    const timer = setTimeout(() => giveUp.abort(), NP_MISSING_WAIT);
    entry.looking = (async () => {
        try {
            const response = await fetch('/api/player/music/missing', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    title: track.title || '',
                    artist: track.artist || '',
                    album: track.album === 'Unknown Album' ? '' : track.album || '',
                    duration_ms: npTrackMs(track),
                }),
                signal: giveUp.signal,
            });
            const data = await response.json();
            entry.found = data && data.success && data.url ? data : null;
        } catch (e) {
            entry.looking = null;   // no answer is no verdict: the next time asks again
        } finally {
            clearTimeout(timer);
        }
        return entry.found;
    })();
    npMissing.set(track, entry);
    return entry.looking;
}

function npTrackMs(track) {
    const duration = Number(track.duration) || 0;   // seconds here, milliseconds from some lists
    return Math.round(Number(track.duration_ms) || (duration > 20000 ? duration : duration * 1000)) || 0;
}

// the next song is looked for while this one plays, so it starts on time
function npPrepareMissing() {
    if (npAutoDownloadQueue) return;
    const next = npNextUp();
    const track = next && npQueue[next.index];
    if (!track || track.file_path) return;
    const had = npMissing.get(track);
    if (had && (had.looking || Date.now() - had.at < NP_MISSING_RETRY)) return;
    void npFindMissingSong(track).then(renderNpQueue);
}

// the queue may have changed since: another look at what's next near the end
function npPrepareMissingNearEnd() {
    if (audioPlayer?.duration - audioPlayer?.currentTime < 40) npPrepareMissing();
}

function npMissingLabel(track) {
    return npMissing.get(track)?.found?.clip ? '30 s clip' : 'Not in library';
}

function npMayGetMusic() {
    try { return window.SoulSyncPerms?.mode?.('music') !== 'none'; } catch (_) { return true; }
}

// "get it": onto the wishlist, or asked for, whichever this profile may do
async function npGetMissingSong(track, button) {
    const entry = npMissing.get(track.missing_row);
    button.disabled = true;
    try {
        const response = await fetch('/api/player/music/request-track', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                title: track.title, artist: track.artist, album: track.album || null,
                duration_ms: npTrackMs(track.missing_row) || null, image_url: track.image_url || null,
            }),
        });
        const data = await response.json();
        if (!data.success) throw new Error(data.message || data.error || "Couldn't get that song");
        if (entry) entry.asked = true;
        showToast(data.skipped ? `${track.title} is in your library already`
            : data.mode === 'ask' ? `Asked for ${track.title}` : `${track.title} is on your wishlist`, 'success');
    } catch (e) {
        button.disabled = false;
        showToast(e.message, 'error');
    }
}

async function playQueueItem(index, options = {}) {
    const generation = npPlaybackGeneration;
    const signal = npPlaybackAbort.signal;
    const isCurrent = () => generation === npPlaybackGeneration && !signal.aborted && (!options.isCurrent || options.isCurrent());
    let autoplayBlocked = false;   // the browser held the sound for a click (#2483)
    if (!isCurrent()) return { status: 'superseded' };
    let releaseSetup;
    if (index < 0 || index >= npQueue.length) return { status: 'empty' };
    if (npLoadingQueueItem) return { status: 'busy' }; // Prevent race condition from double-advance
    // Manual skip / row-click during a crossfade: tear down the stray fade so it
    // can't fire npFinishCrossfade on top of this change. No-op for the
    // legitimate handoff (npFinishCrossfade already cleared the flag first).
    npCancelCrossfade();
    // Registered AFTER the cancel: this load owns the second audio now, and
    // any later load's cancel is what silences it.
    if (options.handoff) npXfadeHandoff = options.handoff;
    npLoadingQueueItem = true;
    npQueueIndex = index;
    const track = npQueue[index];
    npNotePlayed(track, options.playedAt);
    let elsewhere = null;

    try {
        if (!track.file_path && !npAutoDownloadQueue) {
            const ready = npMissing.get(track)?.found;
            if (!ready) {
                setTrackInfo({ title: track.title, artist: track.artist, album: track.album, filename: '',
                    is_library: false, image_url: track.image_url, download_pending: true });
                showLoadingAnimation();
                const loadingText = document.querySelector('.loading-text');
                if (loadingText) loadingText.textContent = 'Looking for this song…';
                // the song before it doesn't play on under this one's name
                if (audioPlayer && !audioPlayer.paused) audioPlayer.pause();
            }
            elsewhere = await npFindMissingSong(track);
            if (!isCurrent()) return { status: 'superseded' };
            if (!elsewhere) throw new Error(`${track.title || 'this song'} isn't in your library`);
        }
        if (!track.file_path && !elsewhere) {
            setTrackInfo({
                title: track.title,
                artist: track.artist,
                album: track.album || 'Waiting for download',
                filename: '',
                is_library: false,
                image_url: track.image_url,
                download_pending: true,
            });
            showLoadingAnimation();
            const loadingText = document.querySelector('.loading-text');
            if (loadingText) loadingText.textContent = 'Downloading queued track…';
            renderNpQueue();
            await npEnsureQueueTrackReady(track, isCurrent);
            if (!isCurrent()) return { status: 'superseded' };
            track.is_library = true;
            if (loadingText) loadingText.textContent = 'Loading track…';
        }
        if (elsewhere) {
            const previousSetup = npPlaybackSetup;
            npPlaybackSetup = new Promise(resolve => { releaseSetup = resolve; });
            await previousSetup;
            if (!isCurrent()) return { status: 'superseded' };
            await stopStream();
            if (!isCurrent()) return { status: 'superseded' };
            setTrackInfo({
                title: track.title,
                artist: track.artist,
                album: track.album,
                filename: '',
                is_library: false,
                is_preview: elsewhere.clip === true,
                not_owned: true,
                missing_row: track,
                image_url: track.image_url || elsewhere.image_url || null,
                artist_id: track.artist_id,
                album_id: track.album_id,
                play_context: track.play_context || null,
            });
            showLoadingAnimation();
            if (audioPlayer) audioPlayer.loop = (npRepeatMode === 'one');
            const playback = await startAudioPlayback(isCurrent, signal, options.handoff || null, elsewhere.url);
            autoplayBlocked = playback?.status === 'blocked';
            if (playback?.status !== 'played') {
                if (playback?.status === 'superseded') return playback;
                // its address may have died: looked for again next time
                if (playback?.status !== 'blocked') {
                    npMissing.delete(track);
                    throw new Error(playback?.error || 'Playback did not start');
                }
            }
        } else if (track.is_library) {
            const previousSetup = npPlaybackSetup;
            npPlaybackSetup = new Promise(resolve => { releaseSetup = resolve; });
            await previousSetup;
            if (!isCurrent()) return { status: 'superseded' };
            // Library track playback flow
            await stopStream();
            if (!isCurrent()) return { status: 'superseded' };
            setTrackInfo({
                title: track.title,
                artist: track.artist,
                album: track.album,
                filename: track.file_path,
                is_library: true,
                image_url: track.image_url,
                id: track.id,
                // A queue row can come from Library v2 (album/artist Play), and
                // those rows address the catalogue by TYPED id — `id` is then a
                // server/legacy id or null. Dropping them here is what left a
                // queued v2 play without play-log attribution and with a dead
                // "Go to artist"; playLibraryTrack has threaded them all along.
                lib2_track_id: track.lib2_track_id || null,
                lib2_album_id: track.lib2_album_id || null,
                legacy_track_id: track.legacy_track_id || null,
                server_track_id: track.server_track_id || null,
                artist_id: track.artist_id,
                lib2_artist_id: track.lib2_artist_id || null,
                album_id: track.album_id,
                bitrate: track.bitrate,
                sample_rate: track.sample_rate,
                // the playlist it was started from (play-playlist.ts): one set to
                // "don't count plays" keeps it out of history and scrobbles
                play_context: track.play_context || null
            });
            showLoadingAnimation();

            const response = await fetch('/api/library/play', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    file_path: track.file_path,
                    title: track.title || '',
                    artist: track.artist || '',
                    album: track.album || '',
                    // Server song id (Navidrome/Subsonic) so playback can fall
                    // back to streaming via the server when the file isn't on
                    // SoulSync's disk (#809). A Library v2 `id` means nothing
                    // to the media server, so only a server/legacy id may be
                    // sent as `track_id` -- same contract as playLibraryTrack.
                    track_id: track.server_track_id || track.legacy_track_id ||
                        (track.lib2_track_id ? null : (track.id || null)),
                    lib2_track_id: track.lib2_track_id || null,
                    legacy_track_id: track.legacy_track_id || null,
                    server_track_id: track.server_track_id || null
                })
            });
            const result = await response.json();
            if (!isCurrent()) return { status: 'superseded' };
            if (!result.success) throw new Error(result.error || 'Failed to start playback');
            // Re-apply repeat-one loop property
            if (audioPlayer) audioPlayer.loop = (npRepeatMode === 'one');
            const playback = await startAudioPlayback(isCurrent, signal, options.handoff || null);
            autoplayBlocked = playback?.status === 'blocked';
            if (playback?.status !== 'played') {
                if (playback?.status === 'superseded') return playback;
                // a refused autoplay is loaded and waiting for play, not a bad track
                if (playback?.status !== 'blocked') throw new Error(playback?.error || 'Playback did not start');
            }
        } else {
            // Non-library (stream) tracks cannot be queued for auto-advance
            // Just show track info — the stream flow handles its own playback
            setTrackInfo({
                title: track.title,
                artist: track.artist,
                album: track.album,
                filename: track.filename || track.file_path,
                is_library: false,
                image_url: track.image_url,
                id: track.id,
                artist_id: track.artist_id,
                album_id: track.album_id,
                bitrate: track.bitrate,
                sample_rate: track.sample_rate
            });
        }
    } catch (error) {
        if (!isCurrent()) return { status: 'superseded' };
        console.error('Queue playback error:', error);
        showToast(`Skipping track: ${error.message}`, 'error');
        hideLoadingAnimation();
        // Auto-skip to next track on failure instead of stopping the queue
        npLoadingQueueItem = false;
        // (never into another round, so a queue where nothing plays stops)
        const next = npShuffleOn ? npShuffleNext(false) : { index: npQueueIndex + 1 };
        const skipping = next !== null && next.index < npQueue.length;
        if (skipping) {
            setTimeout(() => {
                if (isCurrent()) void playQueueItem(next.index, { ...options, playedAt: next.playedAt });
            }, 500);
        }
        // A queue that is moving on to the next track has not failed. Saying
        // 'failed' here made Discover announce "Playback could not start" and
        // then start playing the next track a moment later.
        return skipping
            ? { status: 'skipped', error: error.message }
            : { status: 'failed', error: error.message };
    } finally {
        releaseSetup?.();
        if (isCurrent()) npLoadingQueueItem = false;
    }

    renderNpQueue();
    updateNpPrevNextButtons();
    npTopUpQueue();
    npPrepareMissing();
    if (autoplayBlocked) return { status: 'blocked' };
    return { status: (track.is_library || elsewhere) ? 'played' : 'unsupported' };
}

function npFocusQueueAction(index, action) {
    const list = document.getElementById('np-queue-list');
    const row = list?.querySelectorAll('.np-queue-item')[index];
    const button = row?.querySelector(`[data-queue-action="${action}"]`);
    if (button && !button.disabled) button.focus();
    else if (row) row.querySelector('[data-queue-action="play"]')?.focus();
    else if (list) { list.tabIndex = -1; list.focus(); }
    // a clicked row button was drawn again: this one stands in for it
    if (npClickedControl) npClickedControl = document.activeElement;
}

function npAnnounceQueue(message) {
    let note = document.getElementById('np-queue-announcement');
    if (!note) {
        note = document.createElement('div'); note.id = 'np-queue-announcement';
        note.className = 'np-queue-announcement'; note.setAttribute('role', 'status');
        document.getElementById('np-queue-list')?.after(note);
    }
    note.textContent = message;
}

function renderNpQueue() {
    const listEl = document.getElementById('np-queue-list');
    const emptyEl = document.getElementById('np-queue-empty');
    const countEl = document.getElementById('np-queue-count');
    if (!listEl) return;
    listEl.setAttribute('role', 'list');
    const focused = listEl.contains(document.activeElement) ? document.activeElement : null;
    const focusedIndex = focused?.closest('.np-queue-item')?.dataset.qindex;
    const focusedAction = focused?.dataset.queueAction;

    if (countEl) countEl.textContent = npQueue.length > 0 ? `(${npQueue.length})` : '';

    if (npQueue.length === 0) {
        listEl.innerHTML = '';
        if (emptyEl) emptyEl.classList.remove('hidden');
        npUpdateUpNext();
        npPersistQueue();   // or a cleared queue is back after a reload
        return;
    }

    if (emptyEl) emptyEl.classList.add('hidden');
    listEl.innerHTML = '';

    npQueue.forEach((track, i) => {
        const item = document.createElement('div');
        item.className = 'np-queue-item' + (i === npQueueIndex ? ' active' : '');
        item.setAttribute('role', 'listitem');
        item.setAttribute('aria-label', `${i + 1} of ${npQueue.length}`);

        // Drag-to-reorder
        item.draggable = true;
        item.dataset.qindex = i;
        item.addEventListener('dragstart', npQueueDragStart);
        item.addEventListener('dragover', npQueueDragOver);
        item.addEventListener('drop', npQueueDrop);
        item.addEventListener('dragend', npQueueDragEnd);

        // Album thumbnail
        const art = document.createElement('img');
        art.className = 'np-queue-item-art';
        art.alt = '';
        art.loading = 'lazy';   // a queue can be thousands of songs
        if (track.image_url) {
            art.src = track.image_url;
            art.onerror = () => { art.style.visibility = 'hidden'; };
        } else {
            art.style.visibility = 'hidden';
        }
        item.appendChild(art);

        const info = document.createElement('button');
        info.type = 'button';
        info.className = 'np-queue-item-info np-queue-item-play';
        info.dataset.queueAction = 'play';
        info.setAttribute('aria-label', `Play ${track.title || 'Unknown track'} by ${track.artist || 'Unknown artist'}`);
        info.onclick = () => void playQueueItem(i);

        const title = document.createElement('span');
        title.className = 'np-queue-item-title';
        title.textContent = track.title || 'Unknown Track';

        const artist = document.createElement('span');
        artist.className = 'np-queue-item-artist';
        artist.textContent = track.artist || 'Unknown Artist';

        info.appendChild(title);
        info.appendChild(artist);
        item.appendChild(info);

        // Missing rows expose acquisition progress; ready rows keep the normal
        // equalizer/duration affordance.
        const meta = document.createElement('div');
        meta.className = 'np-queue-item-meta';
        const queueStatus = npQueueStatusLabel(track);
        if (!track.file_path || (track.playback_status && track.playback_status !== 'ready')) {
            const status = document.createElement('span');
            status.className = `np-queue-item-status ${track.playback_status || 'missing'}`;
            status.textContent = queueStatus || 'Missing';
            if (track.playback_error) status.title = track.playback_error;
            meta.appendChild(status);
        } else if (i === npQueueIndex) {
            const eq = document.createElement('div');
            eq.className = 'np-queue-item-eq';
            eq.innerHTML = '<i></i><i></i><i></i>';
            meta.appendChild(eq);
        } else if (track.duration) {
            const dur = document.createElement('span');
            dur.className = 'np-queue-item-duration';
            dur.textContent = formatTime(track.duration);
            meta.appendChild(dur);
        }

        item.appendChild(meta);
        const actions = document.createElement('div');
        actions.className = 'np-queue-item-actions';
        for (const [direction, target, symbol] of [['earlier', i - 1, '↑'], ['later', i + 1, '↓']]) {
            const move = document.createElement('button');
            move.type = 'button'; move.className = 'np-queue-item-move';
            move.dataset.queueAction = direction;
            move.textContent = symbol;
            move.setAttribute('aria-label', `Move ${track.title || 'track'} ${direction}`);
            move.disabled = target < 0 || target >= npQueue.length;
            move.onclick = () => {
                npReorderQueue(i, target);
                npFocusQueueAction(target, direction);
                npAnnounceQueue(`${track.title || 'Track'} moved to position ${target + 1} of ${npQueue.length}`);
            };
            actions.appendChild(move);
        }

        const removeBtn = document.createElement('button');
        removeBtn.type = 'button';
        removeBtn.className = 'np-queue-item-remove';
        removeBtn.dataset.queueAction = 'remove';
        removeBtn.setAttribute('aria-label', `Remove ${track.title || 'track'} from queue`);
        removeBtn.innerHTML = '&#10005;';
        removeBtn.title = 'Remove from queue';
        removeBtn.onclick = (e) => {
            e.stopPropagation();
            removeFromQueue(i);
            npFocusQueueAction(Math.min(i, npQueue.length - 1), 'remove');
            npAnnounceQueue(`${track.title || 'Track'} removed from queue`);
        };
        actions.appendChild(removeBtn);
        item.appendChild(actions);

        listEl.appendChild(item);
    });

    npUpdateUpNext();
    npPersistQueue();
    if (focusedAction && focusedIndex !== undefined) npFocusQueueAction(Number(focusedIndex), focusedAction);
}

// ── Queue persistence across page reloads (localStorage) ──
const NP_QUEUE_STORAGE_KEY = 'soulsync-np-queue';

function npPersistQueue() {
    try {
        if (!npQueue.length) { localStorage.removeItem(NP_QUEUE_STORAGE_KEY); return; }
        localStorage.setItem(NP_QUEUE_STORAGE_KEY, JSON.stringify({
            queue: npQueue,
            index: npQueueIndex,
            more: npMore || undefined,
            savedAt: Date.now(),
        }));
    } catch (e) { /* quota / disabled storage — non-fatal */ }
}

// Restore the saved queue into the panel WITHOUT auto-playing (the user
// reloaded; resume playback is their choice via clicking a row).
function npRestoreQueue() {
    try {
        const raw = localStorage.getItem(NP_QUEUE_STORAGE_KEY);
        if (!raw) return;
        const data = JSON.parse(raw);
        if (data && Array.isArray(data.queue) && data.queue.length) {
            npQueue = npPrepareQueueTracks(data.queue).map(track => {
                const restored = track;
                if (!restored.file_path) {
                    restored.playback_status = 'missing';
                    restored.playback_error = '';
                    restored.download_progress = 0;
                }
                return restored;
            });
            npMore = data.more?.view ? data.more : null;
            // Don't claim a track is "playing" on a fresh load — nothing is.
            npQueueIndex = -1;
            renderNpQueue();
            updateNpPrevNextButtons();
            npScheduleQueuePrefetch();
        }
    } catch (e) { /* corrupt entry — ignore */ }
}

// ── Queue drag-to-reorder ──
let npDragFromIndex = null;

function npQueueDragStart(e) {
    npDragFromIndex = Number(e.currentTarget.dataset.qindex);
    e.currentTarget.classList.add('dragging');
    e.dataTransfer.effectAllowed = 'move';
    // Firefox requires data to be set for drag to fire.
    try { e.dataTransfer.setData('text/plain', String(npDragFromIndex)); } catch (_) {}
}

function npQueueDragOver(e) {
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    const row = e.currentTarget;
    document.querySelectorAll('.np-queue-item.drag-over').forEach(r => r.classList.remove('drag-over'));
    row.classList.add('drag-over');
}

function npQueueDrop(e) {
    e.preventDefault();
    e.stopPropagation();
    const to = Number(e.currentTarget.dataset.qindex);
    npReorderQueue(npDragFromIndex, to);
}

function npQueueDragEnd() {
    document.querySelectorAll('.np-queue-item').forEach(r => r.classList.remove('dragging', 'drag-over'));
    npDragFromIndex = null;
}

// Move a queue item, keeping npQueueIndex pointed at the SAME playing track.
function npReorderQueue(from, to) {
    if (from === null || from === to || from < 0 || to < 0) return;
    if (from >= npQueue.length || to >= npQueue.length) return;
    const [moved] = npQueue.splice(from, 1);
    npQueue.splice(to, 0, moved);

    // Recompute which index now holds the currently-playing track.
    if (npQueueIndex === from) {
        npQueueIndex = to;
    } else if (from < npQueueIndex && to >= npQueueIndex) {
        npQueueIndex -= 1;
    } else if (from > npQueueIndex && to <= npQueueIndex) {
        npQueueIndex += 1;
    }
    renderNpQueue();
    updateNpPrevNextButtons();
    npScheduleQueuePrefetch();
}

// Up-next peek: show the track that plays after the current one, whatever
// shuffle and repeat make that.
// the desktop app's mini player: what comes next, and one of them now. in a
// shuffle only the very next song is known
window.npQueueNext = function (most) {
    const to = npNextUp();
    const after = npShuffleOn
        ? (to && to.index !== npQueueIndex ? [to.index] : [])
        : npQueue.map((_, i) => i).slice(npQueueIndex + 1, npQueueIndex + 1 + most);
    return after.filter((i) => npQueue[i]).map((i) => ({
        title: npQueue[i].title || 'Unknown Track',
        artist: npQueue[i].artist || 'Unknown Artist',
        art: npQueue[i].image_url || '',
        index: i,
    }));
};
window.npQueueJump = (index) => { if (npQueue[index]) void playQueueItem(index); };

function npUpdateUpNext() {
    window.dispatchEvent(new Event('soulsync-dock-queue'));
    const box = document.getElementById('np-upnext');
    if (!box) return;
    const to = npNextUp();
    const next = to && to.index !== npQueueIndex ? npQueue[to.index] : null;
    if (!next) { box.classList.add('hidden'); return; }
    box.classList.remove('hidden');
    const art = document.getElementById('np-upnext-art');
    const title = document.getElementById('np-upnext-title');
    const artist = document.getElementById('np-upnext-artist');
    if (title) title.textContent = next.title || 'Unknown Track';
    if (artist) artist.textContent = next.artist || 'Unknown Artist';
    if (art) {
        if (next.image_url) { art.src = next.image_url; art.style.visibility = ''; art.onerror = () => { art.style.visibility = 'hidden'; }; }
        else { art.style.visibility = 'hidden'; }
    }
}

// Sleep timer: cycle off → 15 → 30 → 45 → 60 → 90 → 120 → end-of-track → off.
// End-of-track pauses when the current track finishes instead of using a
// minute timer. Firing always pauses (never stops) — see npFireSleepTimer.
function npCycleSleepTimer() {
    const steps = [0, 15, 30, 45, 60, 90, 120, 'track'];
    const cur = npSleepEndOfTrack ? 'track' : npSleepMinutes;
    const next = steps[(steps.indexOf(cur) + 1) % steps.length];
    npClearSleepTimer();
    const btn = document.getElementById('np-sleep-btn');
    const label = document.getElementById('np-sleep-label');
    if (next === 'track') {
        npSleepEndOfTrack = true;
        if (label) label.textContent = 'Sleep: track end';
        if (btn) btn.classList.add('active');
    } else if (next > 0) {
        npSleepMinutes = next;
        if (label) label.textContent = `Sleep ${npSleepMinutes}m`;
        if (btn) btn.classList.add('active');
        npSleepTimerId = setTimeout(npFireSleepTimer, npSleepMinutes * 60 * 1000);
    }
    // next === 0 means fully off, already handled by npClearSleepTimer().
}

function npClearSleepTimer() {
    if (npSleepTimerId) { clearTimeout(npSleepTimerId); npSleepTimerId = null; }
    npSleepMinutes = 0;
    npSleepEndOfTrack = false;
    const btn = document.getElementById('np-sleep-btn');
    const label = document.getElementById('np-sleep-label');
    if (label) label.textContent = 'Sleep';
    if (btn) btn.classList.remove('active');
}

function npFireSleepTimer() {
    // Pause, don't stop: handleStop() runs clearTrack(), which wipes
    // the queue (including the persisted copy) — falling asleep to a
    // playlist shouldn't cost the playlist. Pause keeps track + queue
    // so the morning is one tap to resume.
    // Tear down any in-flight crossfade first: the second audio element
    // plays outside audioPlayer, so pausing alone would leave it audible.
    npCancelCrossfade();
    if (audioPlayer && !audioPlayer.paused) audioPlayer.pause();
    setPlayingState(false);
    npWaits.clear();   // a download that comes in doesn't wake anyone
    npClearSleepTimer();
}

function updateNpPrevNextButtons() {
    const canPrev = (npShuffleOn ? npPlayedStep(-1) >= 0 : npQueueIndex > 0) || (audioPlayer && audioPlayer.currentTime > 3);
    // more can come at the batch tail: a skip there fetches it.
    const canNext = npQueueHasNext() || npCanGrow();

    // Full Now Playing modal buttons
    const prevBtn = document.getElementById('np-prev-btn');
    const nextBtn = document.getElementById('np-next-btn');
    if (prevBtn) prevBtn.disabled = !canPrev;
    if (nextBtn) nextBtn.disabled = !canNext;

    // Mini player buttons
    const miniPrevBtn = document.getElementById('mini-prev-btn');
    const miniNextBtn = document.getElementById('mini-next-btn');
    if (miniPrevBtn) miniPrevBtn.disabled = !canPrev;
    if (miniNextBtn) miniNextBtn.disabled = !canNext;
}

// what the now playing "Add to playlist" hands the picker: artist + title,
// or null when the track has no artist to identify it by
function npAddToPlaylistTrack(track) {
    if (!track) return null;
    let title = String(track.title || '');
    const cut = title.indexOf('||');   // some titles are stored "<id>||<title>"
    if (cut >= 0) title = title.slice(cut + 2);
    title = title.trim();
    const artist = String(track.artist || '').trim();
    if (!title || !artist || artist === 'Unknown Artist') return null;
    return { track_name: title, artist_name: artist, album_name: String(track.album || '').trim() };
}

// the button or link clicked last. it keeps the focus after the click, and
// space would press it again (skip another song) instead of pausing. one you
// tabbed to is still pressed with space
let npClickedControl = null;
const NP_PRESSABLE = 'button, a[href], summary, [role="button"]';

function npNoteClickedControl(event) {
    // detail 0 is a press from the keyboard
    if (event.detail > 0) npClickedControl = event.target.closest?.(NP_PRESSABLE) || null;
}

// whether a focused field needs this key itself: one you type in needs them
// all, a slider only the arrows that move it
function npFieldTakesKey(field, key) {
    const tag = (field?.tagName || '').toLowerCase();
    if (tag === 'input' && field.type === 'range') return key.startsWith('Arrow');
    return tag === 'input' || tag === 'textarea' || tag === 'select' || Boolean(field?.isContentEditable);
}

function handlePlayerKeyboardShortcuts(event) {
    if (event.key === 'Tab') npClickedControl = null;
    // ctrl+p, cmd+left and the like belong to the browser
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    // the player app lies over this page: its keys aren't for the song down here
    if (document.body.dataset.playerOpen !== undefined && !npModalOpen) return;
    const focused = document.activeElement;
    // a popover over the player (add to playlist) owns its own keys
    if (focused?.closest?.('[data-popover-layer]')) return;
    // Don't intercept when typing in inputs or when non-player modals are open
    if (npFieldTakesKey(focused, event.key)) return;

    // Only handle when player modal is open OR when no other modal is visible
    const otherModals = document.querySelectorAll('.modal-overlay:not(.hidden):not(#np-modal-overlay)');
    if (otherModals.length > 0 && !npModalOpen) return;

    switch (event.key) {
        case ' ': {
            if (!currentTrack) return;
            const control = focused?.closest?.(NP_PRESSABLE);
            if (control && control !== npClickedControl) return;
            event.preventDefault();
            togglePlayback();
            break;
        }
        case 'ArrowLeft':
            if (!audioPlayer || !audioPlayer.duration) return;
            event.preventDefault();
            audioPlayer.currentTime = Math.max(0, audioPlayer.currentTime - 5);
            break;
        case 'ArrowRight':
            if (!audioPlayer || !audioPlayer.duration) return;
            event.preventDefault();
            audioPlayer.currentTime = Math.min(audioPlayer.duration, audioPlayer.currentTime + 5);
            break;
        case 'ArrowUp':
            if (!currentTrack) return;   // the page scrolls
            event.preventDefault();
            if (audioPlayer) {
                const newVol = Math.min(1, audioPlayer.volume + 0.05);
                audioPlayer.volume = newVol;
                syncVolumeUI(Math.round(newVol * 100));
            }
            break;
        case 'ArrowDown':
            if (!currentTrack) return;
            event.preventDefault();
            if (audioPlayer) {
                const newVol = Math.max(0, audioPlayer.volume - 0.05);
                audioPlayer.volume = newVol;
                syncVolumeUI(Math.round(newVol * 100));
            }
            break;
        case 'm':
        case 'M':
            event.preventDefault();
            handleNpMuteToggle();   // works whether or not the modal is open
            break;
        case 'n':
        case 'N':
            event.preventDefault();
            if (npQueue.length > 0) playNextInQueue();
            break;
        case 'p':
        case 'P':
            event.preventDefault();
            playPreviousInQueue();
            break;
        case 'Escape':
            if (npModalOpen) closeNowPlayingModal();
            break;
        default:
            return; // Don't prevent default for unhandled keys
    }
}

function syncVolumeUI(volumePercent) {
    // Sync both sidebar and modal volume UIs
    const sidebarVol = document.getElementById('volume-slider');
    const npVol = document.getElementById('np-volume-slider');
    const npFill = document.getElementById('np-volume-fill');

    if (sidebarVol) {
        sidebarVol.value = volumePercent;
        sidebarVol.style.setProperty('--volume-percent', volumePercent + '%');
    }
    if (npVol) npVol.value = volumePercent;
    if (npFill) npFill.style.width = volumePercent + '%';
    npPersistVolume(volumePercent);
}

// Remember volume across reloads (Spotify-style). Stored 0..100.
const NP_VOLUME_STORAGE_KEY = 'soulsync-volume';
function npPersistVolume(percent) {
    try { localStorage.setItem(NP_VOLUME_STORAGE_KEY, String(Math.round(percent))); } catch (e) {}
}
function npLoadSavedVolume() {
    try {
        const raw = localStorage.getItem(NP_VOLUME_STORAGE_KEY);
        if (raw === null) return null;
        const v = parseInt(raw, 10);
        return (isFinite(v) && v >= 0 && v <= 100) ? v : null;
    } catch (e) { return null; }
}

function getNpAlbumArtUrl() {
    if (!currentTrack) return null;
    return currentTrack.image_url || currentTrack.album_cover_url || currentTrack.thumb_url || null;
}

// ===============================
// WEB AUDIO VISUALIZER
// ===============================

// Once createMediaElementSource() captures the <audio> element, ALL of its
// output is routed through this AudioContext — so if the context is suspended
// (browsers create it suspended under the autoplay policy, and we init it from
// an async play().then callback that's outside the gesture), the track plays
// but no sound reaches the speakers. Resuming must happen on every play start,
// not only when the visualizer loop runs. Safe to call anytime.
function npEnsureAudioContextRunning() {
    try {
        if (npAudioContext && npAudioContext.state === 'suspended') {
            npAudioContext.resume().catch(() => {});
        }
    } catch (_) { /* no-op */ }
}

// ── what the visualizers may spend ──
// A phone or a small machine draws every other frame: the bars move the same
// to the eye and the battery is spared. Reduced effects and max performance
// (Settings) ask for the same. Nothing is drawn for a surface nobody can see.
function npLiteMotion() {
    const body = document.body;
    if (body && (body.classList.contains('max-performance') || body.classList.contains('reduce-effects'))) return true;
    const mq = (q) => !!(window.matchMedia && window.matchMedia(q).matches);
    if (mq('(max-width: 768px)') || mq('(pointer: coarse)')) return true;
    return (navigator.hardwareConcurrency || 8) <= 4 || (navigator.deviceMemory || 8) <= 4;
}
const NP_LITE_FRAME_MS = 32;
const _npVizLast = { np: 0, sidebar: 0 };
// true when this frame should be drawn (always on a desktop)
function npVizFrameDue(which) {
    if (!npLiteMotion()) return true;
    const now = (window.performance && performance.now) ? performance.now() : Date.now();
    if (now - _npVizLast[which] < NP_LITE_FRAME_MS) return false;
    _npVizLast[which] = now;
    return true;
}
// The sidebar visualizer is hidden on a phone (mobile.css), and asked to be
// off by reduced motion: its loop has nothing to draw into.
function sidebarVizAllowed() {
    if (window.managerCovered?.()) return false; // under the player
    const mq = (q) => !!(window.matchMedia && window.matchMedia(q).matches);
    return !mq('(max-width: 768px)') && !mq('(prefers-reduced-motion: reduce)');
}

function npInitVisualizer() {
    if (npVizInitialized || !audioPlayer) return;
    try {
        if (!npAudioContext) {
            npAudioContext = new (window.AudioContext || window.webkitAudioContext)();
        }
        if (!npMediaSource) {
            npMediaSource = npAudioContext.createMediaElementSource(audioPlayer);
            npAnalyser = npAudioContext.createAnalyser();
            npAnalyser.fftSize = 64;
            npAnalyser.smoothingTimeConstant = 0.8;
            npMediaSource.connect(npAnalyser);
            // out of the speakers or headphones that were picked
            npAnalyser.connect(window.SoulSyncAudioOutput?.speakers(npAudioContext) || npAudioContext.destination);
        }
        npVizInitialized = true;
        // Freshly created contexts start suspended — resume so the rerouted
        // element is actually audible (this is the no-sound-on-play bug).
        npEnsureAudioContextRunning();
    } catch (e) {
        console.warn('Web Audio visualizer init failed, using CSS fallback:', e.message);
        // Mark as CSS fallback
        const viz = document.getElementById('np-visualizer');
        if (viz) viz.classList.add('np-viz-css-fallback');
        npVizInitialized = true; // don't retry
    }
}

// Number of bars in the big album-art visualizer takeover.
const NP_ART_VIZ_BAR_COUNT = 28;

function npBuildArtViz() {
    const container = document.getElementById('np-art-viz');
    if (!container || container.children.length > 0) return;
    for (let i = 0; i < NP_ART_VIZ_BAR_COUNT; i++) {
        const bar = document.createElement('div');
        bar.className = 'np-art-viz-bar';
        container.appendChild(bar);
    }
}

function npStartVisualizerLoop() {
    if (npVizAnimFrame) return; // Already running
    if (!npAnalyser) return; // No analyser — CSS fallback handles it

    if (npAudioContext && npAudioContext.state === 'suspended') {
        npAudioContext.resume();
    }

    const bars = document.querySelectorAll('.np-viz-bar');
    // looked up once, not sixty times a second (the art bars are built before
    // the loop starts, or by npBuildArtViz, which restarts it)
    const artBars = document.querySelectorAll('.np-art-viz-bar');
    const artOn = () => {
        const box = document.querySelector('.np-album-art-container');
        return !!(box && box.classList.contains('viz-on'));
    };
    const bufferLength = npAnalyser.frequencyBinCount;
    const dataArray = new Uint8Array(bufferLength);

    function draw() {
        npVizAnimFrame = requestAnimationFrame(draw);
        if (!npVizFrameDue('np')) return;
        npAnalyser.getByteFrequencyData(dataArray);

        // Map 7 transport bars to frequency bins (skip bin 0 = DC offset)
        for (let i = 0; i < bars.length; i++) {
            const binIndex = Math.min(i + 1, bufferLength - 1);
            const value = dataArray[binIndex] / 255; // 0..1
            const scale = Math.max(0.08, value); // minimum visible height
            bars[i].style.transform = `scaleY(${scale})`;
        }

        // Big album-art visualizer (when toggled on) — same real analyser,
        // spread across more bars for a fuller spectrum.
        // (a transform, not a height: 28 bars resizing was a layout every frame)
        if (artBars.length && artOn()) {
            const span = bufferLength - 1;
            for (let i = 0; i < artBars.length; i++) {
                const binIndex = 1 + Math.floor((i / artBars.length) * span);
                const value = dataArray[Math.min(binIndex, bufferLength - 1)] / 255;
                artBars[i].style.transform = `scaleY(${Math.max(0.06, value)})`;
            }
        }
    }
    draw();
}

function npStopVisualizerLoop() {
    if (npVizAnimFrame) {
        cancelAnimationFrame(npVizAnimFrame);
        npVizAnimFrame = null;
    }
    // Reset bars to min
    const bars = document.querySelectorAll('.np-viz-bar');
    bars.forEach(bar => { bar.style.transform = 'scaleY(0.125)'; });
}

// ===============================
// SIDEBAR AUDIO VISUALIZER
// ===============================

let sidebarVizAnimFrame = null;
let sidebarVisualizerType = 'bars'; // bars | wave | spectrum | mirror | equalizer | none
// The saved type, set when Settings loads. It is a `let`, which code outside
// this script cannot assign, so the React Appearance tab goes through this.
function setSidebarVisualizerType(type) {
    sidebarVisualizerType = type;
}
const SIDEBAR_VIZ_BAR_COUNT = 32;

let _sidebarVizBuiltType = null;

function buildSidebarVizElements(type) {
    const container = document.getElementById('sidebar-visualizer');
    if (!container) return;
    if (_sidebarVizBuiltType === type && container.children.length > 0) return;
    _sidebarVizBuiltType = type;
    container.innerHTML = '';
    container.className = 'sidebar-visualizer';

    if (type === 'bars') {
        container.classList.add('viz-bars');
        for (let i = 0; i < SIDEBAR_VIZ_BAR_COUNT; i++) {
            const bar = document.createElement('div');
            bar.className = 'sidebar-viz-bar';
            container.appendChild(bar);
        }
    } else if (type === 'wave' || type === 'spectrum') {
        container.classList.add('viz-canvas');
        const canvas = document.createElement('canvas');
        canvas.className = 'sidebar-viz-canvas';
        canvas.width = 10;
        canvas.height = 600;
        container.appendChild(canvas);
    } else if (type === 'mirror') {
        container.classList.add('viz-mirror');
        for (let i = 0; i < SIDEBAR_VIZ_BAR_COUNT; i++) {
            const bar = document.createElement('div');
            bar.className = 'sidebar-viz-mirror-bar';
            container.appendChild(bar);
        }
    } else if (type === 'equalizer') {
        container.classList.add('viz-equalizer');
        for (let i = 0; i < SIDEBAR_VIZ_BAR_COUNT; i++) {
            const wrap = document.createElement('div');
            wrap.className = 'sidebar-viz-eq-wrap';
            const bar = document.createElement('div');
            bar.className = 'sidebar-viz-eq-bar';
            const peak = document.createElement('div');
            peak.className = 'sidebar-viz-eq-peak';
            wrap.appendChild(bar);
            wrap.appendChild(peak);
            container.appendChild(wrap);
        }
    }
}

function startSidebarVisualizer() {
    const type = sidebarVisualizerType;
    if (type === 'none') return;
    if (!sidebarVizAllowed()) return;

    const container = document.getElementById('sidebar-visualizer');
    if (!container) return;

    buildSidebarVizElements(type);
    container.classList.add('active');

    if (sidebarVizAnimFrame) return;
    if (!npAnalyser) return;

    const bufferLength = npAnalyser.frequencyBinCount;
    const dataArray = new Uint8Array(bufferLength);
    const hueStart = 200, hueRange = 160;

    // Helper: average frequency bins for a given segment index
    function getBinValue(i, count) {
        const binsPerSeg = Math.max(1, Math.floor((bufferLength - 1) / count));
        let sum = 0;
        const start = i * binsPerSeg + 1;
        for (let b = 0; b < binsPerSeg; b++) sum += dataArray[Math.min(start + b, bufferLength - 1)];
        return (sum / binsPerSeg) / 255;
    }

    // ── Bars ──
    if (type === 'bars') {
        const bars = container.querySelectorAll('.sidebar-viz-bar');
        if (bars.length === 0) return;
        function drawBars() {
            sidebarVizAnimFrame = requestAnimationFrame(drawBars);
            if (!npVizFrameDue('sidebar')) return;
            npAnalyser.getByteFrequencyData(dataArray);
            for (let i = 0; i < bars.length; i++) {
                const value = getBinValue(i, bars.length);
                const scale = Math.max(0.08, value);
                const hue = (hueStart + (i / bars.length) * hueRange + value * 30) % 360;
                bars[i].style.transform = `scaleX(${scale})`;
                bars[i].style.backgroundColor = `hsla(${hue}, 80%, ${50 + value * 15}%, ${0.5 + value * 0.5})`;
            }
        }
        drawBars();

        // ── Wave ──
    } else if (type === 'wave') {
        const canvas = container.querySelector('.sidebar-viz-canvas');
        if (!canvas) return;
        const ctx = canvas.getContext('2d');
        let hueOffset = 0;
        function drawWave() {
            sidebarVizAnimFrame = requestAnimationFrame(drawWave);
            if (!npVizFrameDue('sidebar')) return;
            const ch = container.clientHeight;
            if (ch > 0 && canvas.height !== ch) canvas.height = ch;
            npAnalyser.getByteFrequencyData(dataArray);
            const w = canvas.width, h = canvas.height;
            if (h === 0) return;
            ctx.clearRect(0, 0, w, h);

            let totalEnergy = 0;
            for (let i = 1; i < bufferLength; i++) totalEnergy += dataArray[i];
            const avgEnergy = totalEnergy / (bufferLength - 1) / 255;
            hueOffset = (hueOffset + 0.5) % 360;

            const segments = 64;
            ctx.lineWidth = 3;
            ctx.lineCap = 'round';
            ctx.beginPath();
            for (let i = 0; i <= segments; i++) {
                const y = (i / segments) * h;
                const binIdx = Math.min(Math.floor((i / segments) * (bufferLength - 1)) + 1, bufferLength - 1);
                const value = dataArray[binIdx] / 255;
                const x = (w / 2) + Math.sin((i / segments) * Math.PI * 4 + Date.now() * 0.003) * value * (w - 2) * 0.4;
                if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
            }
            const grad = ctx.createLinearGradient(0, 0, 0, h);
            grad.addColorStop(0, `hsla(${hueOffset + 200}, 80%, 60%, ${0.3 + avgEnergy * 0.7})`);
            grad.addColorStop(0.5, `hsla(${hueOffset + 280}, 80%, 55%, ${0.3 + avgEnergy * 0.7})`);
            grad.addColorStop(1, `hsla(${hueOffset + 360}, 80%, 60%, ${0.3 + avgEnergy * 0.7})`);
            ctx.strokeStyle = grad;
            ctx.stroke();
            ctx.lineWidth = 6;
            ctx.globalAlpha = 0.15 + avgEnergy * 0.2;
            ctx.stroke();
            ctx.globalAlpha = 1;
        }
        drawWave();

        // ── Spectrum (mountain/terrain fill) ──
    } else if (type === 'spectrum') {
        const canvas = container.querySelector('.sidebar-viz-canvas');
        if (!canvas) return;
        const ctx = canvas.getContext('2d');
        let hueOffset = 0;
        // Smoothed values for fluid motion
        const smoothed = new Float32Array(64);

        function drawSpectrum() {
            sidebarVizAnimFrame = requestAnimationFrame(drawSpectrum);
            if (!npVizFrameDue('sidebar')) return;
            const ch = container.clientHeight;
            if (ch > 0 && canvas.height !== ch) canvas.height = ch;
            npAnalyser.getByteFrequencyData(dataArray);
            const w = canvas.width, h = canvas.height;
            if (h === 0) return;
            ctx.clearRect(0, 0, w, h);

            hueOffset = (hueOffset + 0.3) % 360;
            const segments = smoothed.length;

            // Smooth the frequency data
            for (let i = 0; i < segments; i++) {
                const binIdx = Math.min(Math.floor((i / segments) * (bufferLength - 1)) + 1, bufferLength - 1);
                const target = dataArray[binIdx] / 255;
                smoothed[i] += (target - smoothed[i]) * 0.25;
            }

            // Draw filled mountain shape from left edge
            ctx.beginPath();
            ctx.moveTo(0, 0);
            for (let i = 0; i <= segments; i++) {
                const y = (i / segments) * h;
                const value = i < segments ? smoothed[i] : smoothed[segments - 1];
                const x = value * w * 0.95;
                ctx.lineTo(x, y);
            }
            ctx.lineTo(0, h);
            ctx.closePath();

            // Gradient fill
            const fillGrad = ctx.createLinearGradient(0, 0, 0, h);
            fillGrad.addColorStop(0, `hsla(${hueOffset + 200}, 85%, 55%, 0.7)`);
            fillGrad.addColorStop(0.25, `hsla(${hueOffset + 240}, 80%, 50%, 0.6)`);
            fillGrad.addColorStop(0.5, `hsla(${hueOffset + 290}, 85%, 50%, 0.65)`);
            fillGrad.addColorStop(0.75, `hsla(${hueOffset + 330}, 80%, 50%, 0.6)`);
            fillGrad.addColorStop(1, `hsla(${hueOffset + 360}, 85%, 55%, 0.7)`);
            ctx.fillStyle = fillGrad;
            ctx.fill();

            // Bright edge line
            ctx.beginPath();
            ctx.moveTo(0, 0);
            for (let i = 0; i <= segments; i++) {
                const y = (i / segments) * h;
                const value = i < segments ? smoothed[i] : smoothed[segments - 1];
                ctx.lineTo(value * w * 0.95, y);
            }
            const lineGrad = ctx.createLinearGradient(0, 0, 0, h);
            lineGrad.addColorStop(0, `hsla(${hueOffset + 200}, 90%, 70%, 0.9)`);
            lineGrad.addColorStop(0.5, `hsla(${hueOffset + 290}, 90%, 65%, 0.9)`);
            lineGrad.addColorStop(1, `hsla(${hueOffset + 360}, 90%, 70%, 0.9)`);
            ctx.strokeStyle = lineGrad;
            ctx.lineWidth = 1.5;
            ctx.stroke();

            // Outer glow
            ctx.lineWidth = 4;
            ctx.globalAlpha = 0.2;
            ctx.stroke();
            ctx.globalAlpha = 1;
        }
        drawSpectrum();

        // ── Mirror (bars from center outward) ──
    } else if (type === 'mirror') {
        const bars = container.querySelectorAll('.sidebar-viz-mirror-bar');
        if (bars.length === 0) return;
        function drawMirror() {
            sidebarVizAnimFrame = requestAnimationFrame(drawMirror);
            if (!npVizFrameDue('sidebar')) return;
            npAnalyser.getByteFrequencyData(dataArray);
            const half = Math.floor(bars.length / 2);
            for (let i = 0; i < half; i++) {
                const value = getBinValue(i, half);
                const scale = Math.max(0.06, value);
                const hue = (hueStart + (i / half) * hueRange + value * 30) % 360;
                const color = `hsla(${hue}, 80%, ${50 + value * 15}%, ${0.5 + value * 0.5})`;
                // Top half — mirror index from center
                const topIdx = half - 1 - i;
                const bottomIdx = half + i;
                bars[topIdx].style.transform = `scaleX(${scale})`;
                bars[topIdx].style.backgroundColor = color;
                if (bottomIdx < bars.length) {
                    bars[bottomIdx].style.transform = `scaleX(${scale})`;
                    bars[bottomIdx].style.backgroundColor = color;
                }
            }
        }
        drawMirror();

        // ── Equalizer (bars with falling peak indicators) ──
    } else if (type === 'equalizer') {
        const wraps = container.querySelectorAll('.sidebar-viz-eq-wrap');
        if (wraps.length === 0) return;
        const peaks = new Float32Array(wraps.length);
        const peakVelocity = new Float32Array(wraps.length);

        function drawEqualizer() {
            sidebarVizAnimFrame = requestAnimationFrame(drawEqualizer);
            if (!npVizFrameDue('sidebar')) return;
            npAnalyser.getByteFrequencyData(dataArray);
            for (let i = 0; i < wraps.length; i++) {
                const value = getBinValue(i, wraps.length);
                const scale = Math.max(0.06, value);
                const hue = (hueStart + (i / wraps.length) * hueRange + value * 30) % 360;
                const barEl = wraps[i].querySelector('.sidebar-viz-eq-bar');
                const peakEl = wraps[i].querySelector('.sidebar-viz-eq-peak');

                barEl.style.transform = `scaleX(${scale})`;
                barEl.style.backgroundColor = `hsla(${hue}, 80%, ${50 + value * 15}%, ${0.5 + value * 0.5})`;

                // Peak hold with gravity
                if (value > peaks[i]) {
                    peaks[i] = value;
                    peakVelocity[i] = 0;
                } else {
                    peakVelocity[i] += 0.002; // gravity
                    peaks[i] = Math.max(0, peaks[i] - peakVelocity[i]);
                }
                const peakPos = Math.max(0.06, peaks[i]);
                peakEl.style.left = `${peakPos * 100}%`;
                peakEl.style.backgroundColor = `hsla(${hue}, 90%, 75%, ${0.6 + peaks[i] * 0.4})`;
                peakEl.style.boxShadow = `0 0 4px hsla(${hue}, 90%, 70%, ${peaks[i] * 0.5})`;
            }
        }
        drawEqualizer();
    }
}

function stopSidebarVisualizer() {
    if (sidebarVizAnimFrame) {
        cancelAnimationFrame(sidebarVizAnimFrame);
        sidebarVizAnimFrame = null;
    }
    const container = document.getElementById('sidebar-visualizer');
    if (container) {
        container.classList.remove('active');
    }
}

// A window dragged narrow, or a tablet turned on its side, crosses the phone
// width while music plays: stop the loop the phone layout hides, start it back.
if (window.matchMedia) {
    const _vizWidth = window.matchMedia('(max-width: 768px)');
    const _onVizWidth = () => {
        if (!sidebarVizAllowed()) stopSidebarVisualizer();
        else if (typeof isPlaying !== 'undefined' && isPlaying) { npInitVisualizer(); startSidebarVisualizer(); }
    };
    if (_vizWidth.addEventListener) _vizWidth.addEventListener('change', _onVizWidth);
    window.addEventListener('ss:manager-covered', _onVizWidth);
}

// Listen for visualizer type changes in settings — use isPlaying (not wasRunning)
// so switching from 'none' to a real type while music plays starts the visualizer
document.addEventListener('change', (e) => {
    if (e.target.id === 'sidebar-visualizer-type') {
        const newType = e.target.value;
        stopSidebarVisualizer();
        _sidebarVizBuiltType = null; // force rebuild for new type
        sidebarVisualizerType = newType;
        if (isPlaying && newType !== 'none') {
            npInitVisualizer();
            startSidebarVisualizer();
        }
    }
});

// ===============================
// RADIO MODE
// ===============================

// Map a /api/library/radio row into a queue entry (shared by the seeded
// refill fetch and the Library Radio starter).
function npMapRadioTrack(t) {
    return {
        title: t.title || 'Unknown Track',
        artist: t.artist || 'Unknown Artist',
        album: t.album || 'Unknown Album',
        file_path: t.file_path,
        filename: t.file_path,
        is_library: true,
        image_url: t.image_url || null,
        id: t.server_track_id || t.legacy_track_id || null,
        lib2_track_id: t.lib2_track_id || t.id,
        lib2_album_id: t.lib2_album_id || t.album_id,
        lib2_artist_id: t.lib2_artist_id || t.artist_id,
        server_track_id: t.server_track_id || null,
        legacy_track_id: t.legacy_track_id || null,
        artist_id: t.artist_id,
        album_id: t.album_id,
        bitrate: t.bitrate,
        sample_rate: t.sample_rate
    };
}

// Library Radio: a seedless station across the WHOLE library (ranked-random
// server side — popularity nudges, not pure noise). Entry point is the Radio
// button on the library page. Once the first batch plays, refills go through
// the normal seeded radio path (each playing track has a library id).
async function startLibraryRadio() {
    try {
        const resp = await fetch('/api/library/radio?library=1&limit=50');
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        if (!data.success || !data.tracks || data.tracks.length === 0) {
            showToast('No playable library tracks found for radio', 'error');
            return;
        }
        // Fresh station: replace the queue + any prior radio state, exactly
        // like startArtistRadioById does.
        npCancelCrossfade();
        npRadioMode = false;
        clearQueue();
        if (audioPlayer && !audioPlayer.paused) audioPlayer.pause();
        npQueue = data.tracks.map(npMapRadioTrack);
        renderNpQueue();
        // Context BEFORE enabling radio — npSetRadioMode keeps a specific
        // "<X> Radio" label when one is already set.
        npSetPlayContext('Library Radio');
        npSetRadioMode(true, { toast: false });
        npRadioFrom = '';   // the whole library, no song to stay near
        await playQueueItem(0);
        showToast('Library Radio on - shuffling your whole library', 'success');
    } catch (e) {
        console.warn('Library radio failed:', e);
        showToast(`Failed to start Library Radio: ${e.message}`, 'error');
    }
}
window.startLibraryRadio = startLibraryRadio;

// a radio from an album, an artist or a playlist: opens with one of its songs,
// then what fits it, and goes on like any radio. false when nothing plays
async function startSetRadio(kind, id, name) {
    try {
        const resp = await fetch(`/api/library/radio?${new URLSearchParams({ kind, id, limit: 25 })}`);
        const data = await resp.json();
        if (!resp.ok || !data.success) throw new Error(data.error || `HTTP ${resp.status}`);
        if (!data.tracks.length) {
            showToast(`Nothing from ${name} is on disk yet`, 'info');
            return false;
        }
        const playing = playTrackList(data.tracks.map(npMapRadioTrack), `${name} Radio`);
        const queue = npQueue;
        const result = await playing;
        // something else was started while it loaded
        if (npQueue !== queue || result?.status === 'superseded') return false;
        npSetRadioMode(true, { toast: false, fetchIfNeeded: true });
        return result?.status !== 'failed';
    } catch (e) {
        console.warn('Radio failed:', e);
        showToast(`Couldn't start a radio from ${name}`, 'error');
        return false;
    }
}
window.startSetRadio = startSetRadio;

// Play an acquisition-aware track list. Owned rows start immediately; missing
// rows enter the same queue and are downloaded, verified and imported ahead of
// playback. Radio mode stays off because a playlist still has a fixed end.
async function playTrackList(tracks, contextName, options = {}) {
    if (options.isCurrent && !options.isCurrent()) return { status: 'superseded' };
    var list = (tracks || []).filter(function (t) {
        if (!t) return false;
        if (t.file_path) return true;
        const title = t.title || t.name;
        const firstArtist = Array.isArray(t.artists) ? t.artists[0] : null;
        const artist = t.artist || t.artist_name || (typeof firstArtist === 'object' ? firstArtist?.name : firstArtist);
        return Boolean(title && artist);
    });
    if (!list.length) {
        showToast('This list has no usable track metadata', 'info');
        return { status: 'empty' };
    }
    window.cancelPendingPlayback();
    npCancelCrossfade();
    npRadioMode = false;
    clearQueue();
    if (audioPlayer && !audioPlayer.paused) audioPlayer.pause();
    npQueue = npPrepareQueueTracks(list);
    npMore = options.more || null;
    renderNpQueue();
    npSetPlayContext(contextName || 'Playlist');
    npScheduleQueuePrefetch();
    return await playQueueItem(0, options);
}
window.playTrackList = playTrackList;

// ===============================
// ENDLESS SHUFFLE
// ===============================

const NP_MORE_FIRST = 100;     // songs a shuffle starts with
const NP_MORE_BATCH = 50;      // and how many it adds as the queue runs low
const NP_KEEP_PLAYED = 50;     // played rows such a queue keeps

// a row of /api/library/v2/songs/shuffle as the queue takes it (the same as
// songQueueTrack in the library page's -library-v2.songs.ts)
function npMapLibrarySong(song) {
    const title = song.title || 'Unknown Track';
    const artist = song.artist_name || 'Unknown Artist';
    return {
        title,
        name: title,
        artist,
        artists: [{ name: artist }],
        album: song.album_title || 'Unknown Album',
        file_path: song.file_path,
        filename: song.file_path,
        is_library: true,
        playback_status: 'ready',
        image_url: song.album_thumb_url || null,
        id: null,
        lib2_track_id: song.track_id,
        lib2_album_id: Number(song.album_id),
        lib2_artist_id: Number(song.artist_id) || null,
        track_number: song.track_number,
        duration: song.duration,
        bitrate: song.bitrate
    };
}

// the next songs of a shuffle and where it goes on: `next` is null once every
// song that matches was handed out
async function npShuffleBatch(more, count) {
    const params = new URLSearchParams({ ...more.view, count, after: more.after || '0' });
    if (more.after) params.set('seed', more.seed);
    const resp = await fetch(`/api/library/v2/songs/shuffle?${params}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    if (!data.success) throw new Error(data.error || 'no songs');
    return {
        songs: (data.songs || []).filter(song => song.file_path).map(npMapLibrarySong),
        more: { view: more.view, seed: data.seed, after: data.next },
    };
}

// shuffle everything a library view shows, however much that is. view: the
// songs list's filters. every song plays once, then it starts over in another
// order. throws when the songs can't be loaded
async function shuffleLibraryView(view, contextName) {
    const first = await npShuffleBatch({ view: view || {} }, NP_MORE_FIRST);
    if (!first.songs.length) return { status: 'empty' };
    // all of it is in the queue already: a queue like any other
    return playTrackList(first.songs, contextName, { more: first.more.after ? first.more : null });
}
window.shuffleLibraryView = shuffleLibraryView;

async function npFetchMoreSongs({ advance = false } = {}) {
    if (advance) npRadioAdvance = currentTrack;
    if (npMoreFetching === npQueue) return;
    const queue = npMoreFetching = npQueue;
    const more = npMore;
    try {
        let batch = await npShuffleBatch(more, NP_MORE_BATCH);
        // the round ended on the last song it gave: the next one starts
        if (!batch.songs.length && more.after) batch = await npShuffleBatch({ view: more.view }, NP_MORE_BATCH);
        // radio took over, or another queue did
        if (npQueue !== queue || npMore !== more) return;
        npMore = batch.songs.length ? batch.more : null;
        // a new round doesn't start with what just played
        const justNow = new Set(queue.slice(-20).map(track => track.lib2_track_id));
        const again = batch.songs.filter(song => justNow.has(song.lib2_track_id));
        npTrimPlayed();
        queue.push(...npPrepareQueueTracks([...batch.songs.filter(song => !again.includes(song)), ...again]));
        renderNpQueue();
        updateNpPrevNextButtons();
        const waiting = npRadioAdvance !== null && npRadioAdvance === currentTrack;
        npRadioAdvance = null;
        if (waiting && npQueueHasNext()) playNextInQueue();
    } catch (e) {
        // the next song asks again; only a silence needs explaining
        console.warn('Loading more songs failed:', e);
        if (advance) showToast("Couldn't load more songs", 'error');
    } finally {
        if (npMoreFetching === queue) npMoreFetching = null;
    }
}

// an endless queue keeps the last songs it played, not every one of them
function npTrimPlayed() {
    const now = npQueue[npQueueIndex];
    const heard = npShuffleOn
        ? npPlayed.slice(0, npPlayedAt).map(p => p.track).filter(track => npQueue.includes(track))
        : npQueue.slice(0, Math.max(0, npQueueIndex));
    const gone = new Set([...new Set(heard)].slice(0, -NP_KEEP_PLAYED));
    gone.delete(now);
    if (!gone.size) return;
    npQueue.splice(0, npQueue.length, ...npQueue.filter(track => !gone.has(track)));
    npQueueIndex = npQueue.indexOf(now);
}
window.isQueueAutoDownloadEnabled = () => npAutoDownloadQueue;

// what played, the newest last, for the radio
function npNoteRecentlyPlayed(id) {
    if (!id) return;
    npRecentlyPlayedIds = [...npRecentlyPlayedIds.filter(x => String(x) !== String(id)), id].slice(-50);
}

// the next radio songs onto the end of the queue. advance: the song ended or
// was skipped at the end of the queue, so go on as soon as they're here.
// quiet: a refill nobody asked for just now says nothing
async function npFetchRadioTracks({ advance = false, quiet = false } = {}) {
    const trackId = npRadioTrackId(currentTrack);
    if (!trackId) return;
    if (advance) npRadioAdvance = currentTrack;
    if (npRadioFetching === npQueue) return;
    const queue = npRadioFetching = npQueue;
    try {
        const key = (id) => String(id);
        const queued = queue.map(npRadioTrackId).filter(Boolean).map(key);
        // a song picked by hand since is what the radio goes on from
        if (npRadioFrom === null || (npRadioFrom !== '' && !queued.includes(key(trackId)))) npRadioFrom = trackId;
        const params = new URLSearchParams({ track_id: trackId, limit: 20 });
        const recent = npRecentlyPlayedIds.filter(id => key(id) !== key(trackId)).slice(-5).reverse();
        if (recent.length) params.set('recent', recent.join(','));
        if (npRadioFrom !== '') params.set('from', npRadioFrom);
        params.set('exclude', [...new Set([...queued, ...npRecentlyPlayedIds.map(key)])].slice(-250).join(','));
        const resp = await fetch(`/api/library/radio?${params}`);
        if (!resp.ok) {
            console.warn('Radio endpoint returned', resp.status);
            return;
        }
        const data = await resp.json();
        // radio was turned off, or another queue took over meanwhile
        if (!npRadioMode || npQueue !== queue) return;
        const there = new Set(queue.map(npRadioTrackId).filter(Boolean).map(key));
        const fresh = (data.tracks || []).map(npMapRadioTrack).filter(t => !there.has(key(npRadioTrackId(t))));
        if (!fresh.length) {
            if (!quiet) showToast('Radio: No similar tracks found', 'info');
            return;
        }
        queue.push(...fresh);
        if (!quiet) showToast(`Radio: Added ${fresh.length} similar tracks`, 'success');
        renderNpQueue();
        updateNpPrevNextButtons();
        // only while it's still the song that was waiting
        const waiting = npRadioAdvance !== null && npRadioAdvance === currentTrack;
        npRadioAdvance = null;
        if (waiting) playNextInQueue();
    } catch (e) {
        console.warn('Radio fetch error:', e);
    } finally {
        if (npRadioFetching === queue) npRadioFetching = null;
    }
}

// Media Session API
function initMediaSession() {
    if (!('mediaSession' in navigator)) return;

    navigator.mediaSession.setActionHandler('play', () => {
        if (audioPlayer && currentTrack) {
            audioPlayer.play().then(() => setPlayingState(true));
        }
    });
    navigator.mediaSession.setActionHandler('pause', () => {
        if (audioPlayer) {
            audioPlayer.pause();
            setPlayingState(false);
        }
    });
    navigator.mediaSession.setActionHandler('stop', () => {
        handleStop();
    });
    navigator.mediaSession.setActionHandler('seekbackward', () => {
        if (audioPlayer && audioPlayer.duration) {
            audioPlayer.currentTime = Math.max(0, audioPlayer.currentTime - 10);
        }
    });
    navigator.mediaSession.setActionHandler('seekforward', () => {
        if (audioPlayer && audioPlayer.duration) {
            audioPlayer.currentTime = Math.min(audioPlayer.duration, audioPlayer.currentTime + 10);
        }
    });
    navigator.mediaSession.setActionHandler('previoustrack', () => {
        if (npQueue.length > 0) playPreviousInQueue();
    });
    navigator.mediaSession.setActionHandler('nexttrack', () => {
        if (npQueue.length > 0) playNextInQueue();
    });
    // Scrub from the lock screen / notification scrubber.
    try {
        navigator.mediaSession.setActionHandler('seekto', (details) => {
            if (!audioPlayer || !isFinite(audioPlayer.duration)) return;
            if (details.fastSeek && 'fastSeek' in audioPlayer) {
                audioPlayer.fastSeek(details.seekTime);
            } else if (typeof details.seekTime === 'number') {
                audioPlayer.currentTime = details.seekTime;
            }
            updateMediaSessionPositionState();
        });
    } catch (e) { /* some browsers don't support seekto — handlers above still work */ }
}

// Verification playback (quarantine / unverified review + A/B compare) is for
// checking whether a downloaded file is the right song, not listening — keep it
// out of play history, stats, taste/mixes, and now-playing / scrobbles.
function _isNonCountingPlayContext(ctx) {
    if (!ctx || typeof ctx !== 'object') return false;
    const type = String(ctx.type || '').trim().toLowerCase();
    return type === 'quarantine' || type === 'review';
}

// Log a SoulSync play once a track has been heard ~10s — feeds 'recently
// played' + smart-radio recency. 10s is a "play" for SoulSync's own stats,
// but it is NOT a scrobble: the row only becomes scrobble-eligible via
// npMaybeMarkScrobbleEligible once the Last.fm threshold is reached.
let npPlayLogged = false;
let npPlayId = null;
let npPlayGeneration = 0;
function npMaybeLogPlay() {
    if (npPlayLogged || !currentTrack || !audioPlayer) return;
    // a 30s clip or a quarantine/review check isn't a listen: it would land
    // in recently played, stats, and smart-radio recency for a song nobody chose to listen to
    if (currentTrack.is_preview || _isNonCountingPlayContext(currentTrack.play_context)) return;
    if (!isFinite(audioPlayer.currentTime) || audioPlayer.currentTime < 10) return;
    npPlayLogged = true;   // set first so a slow request can't double-fire
    const gen = npPlayGeneration;   // a late response for a skipped track must not claim this track's id
    try {
        fetch('/api/library/log-play', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                track: {
                    id: currentTrack.id,
                    lib2_track_id: currentTrack.lib2_track_id || null,
                    legacy_track_id: currentTrack.legacy_track_id || null,
                    server_track_id: currentTrack.server_track_id || null,
                    title: currentTrack.title,
                    artist: currentTrack.artist,
                    album: currentTrack.album,
                },
                duration_ms: Math.round((audioPlayer.duration || 0) * 1000),
                context: currentTrack.play_context || null,
            }),
        }).then(r => (r && r.ok) ? r.json() : null)
          .then(d => { if (d && d.play_id != null && gen === npPlayGeneration) npPlayId = d.play_id; })
          .catch(() => {});   // fire-and-forget; logging must never affect playback
    } catch (e) { /* non-fatal */ }
}

// Tell Last.fm / ListenBrainz what is playing ("now playing", never a
// scrobble) once the track has really started: a second in, so a track
// skipped straight past never shows. Previews never count.
let npNowPlayingSent = false;
// somebody follows along (Discord status): say when it pauses, goes on or jumps
let npFollowed = false;
let npFollowTimer = null;
function npNowPlayingBody() {
    return {
        track: {
            title: _stripSourceIdPrefix(currentTrack.title) || '',
            artist: _stripSourceIdPrefix(currentTrack.artist) || '',
            album: _stripSourceIdPrefix(currentTrack.album) || '',
        },
        duration_ms: Math.round((audioPlayer.duration || 0) * 1000) || 0,
        context: currentTrack.play_context || null,
    };
}
function npTellFollower(gone) {
    clearTimeout(npFollowTimer);
    const playing = !gone && !!currentTrack && !!audioPlayer && !audioPlayer.paused && !audioPlayer.ended;
    // a new song says so itself once it has really started
    if (playing && !npNowPlayingSent) return;
    fetch('/api/library/now-playing', {
        method: 'POST',
        keepalive: true,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            ...(playing ? npNowPlayingBody() : {}),
            going_on: true,
            playing,
            position_ms: playing ? Math.round(audioPlayer.currentTime * 1000) : 0,
        }),
    }).catch(() => {});   // must never affect playback
}
function npFollowChange() {
    if (!npFollowed) return;
    // changing songs pauses and starts again: wait until it settles
    clearTimeout(npFollowTimer);
    npFollowTimer = setTimeout(() => npTellFollower(false), 1200);
}
window.addEventListener('pagehide', () => { if (npFollowed && currentTrack) npTellFollower(true); });
function npMaybeSendNowPlaying() {
    if (npNowPlayingSent || !currentTrack || !audioPlayer) return;
    if (currentTrack.is_preview || _isNonCountingPlayContext(currentTrack.play_context)) return;
    if (!isFinite(audioPlayer.currentTime) || audioPlayer.currentTime < 1) return;
    npNowPlayingSent = true;   // set first so a slow request can't double-fire
    try {
        fetch('/api/library/now-playing', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(npNowPlayingBody()),
        }).then(r => (r && r.ok) ? r.json() : null)
          .then(d => { npFollowed = !!(d && d.follow); })
          .catch(() => {});   // fire-and-forget; must never affect playback
    } catch (e) { /* non-fatal */ }
}

// Mark the current play scrobble-eligible once it satisfies the Last.fm rule:
// played for at least half the track's duration or 4 minutes, whichever comes
// first (tracks of 30s or less never scrobble). Unknown durations (streams)
// fall back to the 4-minute cap. Seeking past the threshold counts — this is
// a heuristic for "actually listened", not an audit.
let npScrobbleEligibleSent = false;
function npMaybeMarkScrobbleEligible() {
    if (npScrobbleEligibleSent || npPlayId == null || !currentTrack || !audioPlayer) return;
    const dur = audioPlayer.duration;
    const effectiveDur = (isFinite(dur) && dur > 0) ? dur : Infinity;
    if (effectiveDur <= 30) return;
    if (!isFinite(audioPlayer.currentTime)) return;
    if (audioPlayer.currentTime < Math.min(effectiveDur / 2, 240)) return;
    npScrobbleEligibleSent = true;   // set first so a slow request can't double-fire
    try {
        fetch('/api/library/log-play/eligible', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ play_id: npPlayId }),
        }).catch(() => {});   // fire-and-forget; scrobbling must never affect playback
    } catch (e) { /* non-fatal */ }
}

// timeupdate fires ~4x/s; only push position to the OS ~1x/s.
let _npPosStateLast = 0;
function npThrottledPositionState() {
    const now = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
    if (now - _npPosStateLast < 950) return;
    _npPosStateLast = now;
    updateMediaSessionPositionState();
}

// Feeds the lock-screen scrubber its progress (elapsed / duration / rate).
// Without this the OS shows a dead, position-less media control.
function updateMediaSessionPositionState() {
    if (!('mediaSession' in navigator) || !('setPositionState' in navigator.mediaSession)) return;
    if (!audioPlayer || !isFinite(audioPlayer.duration) || audioPlayer.duration <= 0) return;
    try {
        navigator.mediaSession.setPositionState({
            duration: audioPlayer.duration,
            playbackRate: audioPlayer.playbackRate || 1,
            position: Math.min(audioPlayer.currentTime, audioPlayer.duration),
        });
    } catch (e) { /* invalid state (e.g. mid-load) — skip this tick */ }
}

function updateMediaSessionMetadata() {
    if (!('mediaSession' in navigator) || !currentTrack) return;
    const artwork = [];
    const artUrl = getNpAlbumArtUrl();
    if (artUrl) artwork.push({ src: artUrl, sizes: '512x512', type: 'image/jpeg' });

    navigator.mediaSession.metadata = new MediaMetadata({
        title: currentTrack.title || 'Unknown Track',
        artist: currentTrack.artist || 'Unknown Artist',
        album: currentTrack.album || 'Unknown Album',
        artwork: artwork
    });
}

function updateMediaSessionPlaybackState() {
    if (!('mediaSession' in navigator)) return;
    if (!currentTrack) {
        navigator.mediaSession.playbackState = 'none';
    } else {
        navigator.mediaSession.playbackState = isPlaying ? 'playing' : 'paused';
    }
}

// ===============================
