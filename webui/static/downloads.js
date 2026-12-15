// Shared lifecycle for every download-missing modal, including re-opened active jobs.
function installDownloadModalScrollLock() {
    const selector = '.download-missing-modal';
    const sync = () => {
        const open = [...document.querySelectorAll(selector)].some(modal =>
            !modal.hidden && getComputedStyle(modal).display !== 'none');
        document.documentElement.classList.toggle('download-modal-open', open);
    };
    const containsModal = node => node.nodeType === 1 &&
        (node.matches(selector) || node.querySelector(selector));
    const observer = new MutationObserver(records => {
        if (records.some(record => record.type === 'attributes'
            ? record.target.matches(selector)
            : [...record.addedNodes, ...record.removedNodes].some(containsModal))) sync();
    });
    observer.observe(document.body, {childList: true, subtree: true, attributes: true,
                                    attributeFilter: ['style', 'class', 'hidden']});
    sync();
    return () => {
        observer.disconnect();
        document.documentElement.classList.remove('download-modal-open');
    };
}
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', installDownloadModalScrollLock, {once: true});
} else {
    installDownloadModalScrollLock();
}

// WING IT — Download without metadata discovery
// ==================================================================================

// Blocklist (Phase 2b): when a download is refused because the artist/album/track
// is on the blocklist, the backend returns {blocked:true,...}. Ask the user
// whether to override; callers re-POST with ignore_blocklist:true on confirm.
function confirmBlockedDownload(data) {
    const what = data.blocked_entity_type || 'item';
    const name = data.blocked_name || 'this item';
    return confirm(`"${name}" is on your blocklist (${what} blocked).\n\nDownload anyway?`);
}

function _toggleWingItDropdown(btn, urlHash) {
    // Remove any existing dropdown
    const existing = document.querySelector('.wing-it-dropdown.visible');
    if (existing) { existing.classList.remove('visible'); setTimeout(() => existing.remove(), 150); return; }

    const wrap = btn.closest('.wing-it-wrap');
    if (!wrap) return;

    const dropdown = document.createElement('div');
    dropdown.className = 'wing-it-dropdown';
    dropdown.innerHTML = `
        <button class="wing-it-dropdown-item" data-action="download">
            <span class="wing-it-dropdown-icon">⬇️</span>
            <span class="wing-it-dropdown-label">Download</span>
            <span class="wing-it-dropdown-hint">Raw names</span>
        </button>
        <button class="wing-it-dropdown-item" data-action="sync">
            <span class="wing-it-dropdown-icon">🔄</span>
            <span class="wing-it-dropdown-label">Sync to Server</span>
            <span class="wing-it-dropdown-hint">Best-effort</span>
        </button>
    `;

    dropdown.querySelectorAll('.wing-it-dropdown-item').forEach(item => {
        item.addEventListener('click', () => {
            dropdown.classList.remove('visible');
            setTimeout(() => dropdown.remove(), 150);
            const action = item.dataset.action;
            if (action === 'download') {
                _wingItAction(urlHash, 'download');
            } else {
                _wingItAction(urlHash, 'sync');
            }
        });
    });

    // Flip dropdown direction if button is in the top portion of viewport
    const btnRect = btn.getBoundingClientRect();
    if (btnRect.top < 200) dropdown.classList.add('flip-down');

    wrap.appendChild(dropdown);
    requestAnimationFrame(() => dropdown.classList.add('visible'));

    // Close on outside click
    setTimeout(() => {
        const closeHandler = e => {
            if (!dropdown.contains(e.target) && e.target !== btn) {
                dropdown.classList.remove('visible');
                setTimeout(() => dropdown.remove(), 150);
                document.removeEventListener('click', closeHandler);
            }
        };
        document.addEventListener('click', closeHandler);
    }, 50);
}

function _wingItAction(urlHash, action) {
    if (urlHash) {
        // Called from a modal — use _wingItFromModal logic
        const state = listenbrainzPlaylistStates[urlHash] || youtubePlaylistStates[urlHash] || {};
        const tracks = state.tracks || state.rawTracks || state.playlist?.tracks || [];
        const name = state.playlistName || state.name || state.playlist?.name || 'Playlist';
        const isTidal = state.is_tidal_playlist;
        const isQobuz = state.is_qobuz_playlist;
        const isLB = state.is_listenbrainz_playlist;
        const isBeatport = state.is_beatport_playlist;
        const isDeezer = state.is_deezer_playlist;
        const source = isLB ? 'ListenBrainz' : isTidal ? 'Tidal' : isQobuz ? 'Qobuz' : isDeezer ? 'Deezer' : isBeatport ? 'Beatport' : 'YouTube';

        if (!tracks.length) {
            showToast('No tracks available for Wing It', 'error');
            return;
        }

        if (action === 'sync') {
            // Sync inline — keep modal open
            _wingItSyncFromModal(urlHash, tracks, name, isLB);
        } else {
            // Download — close modal, open download modal
            const modal = document.getElementById(`youtube-discovery-modal-${urlHash}`);
            if (modal) modal.remove();
            const overlay = document.getElementById(`youtube-discovery-overlay-${urlHash}`);
            if (overlay) overlay.remove();
            wingItDownload(tracks, name, source, null, true);
        }
    }
}

async function _wingItSyncFromModal(urlHash, tracks, name, isLB) {
    showToast('Starting Wing It sync...', 'info');
    updateYouTubeModalButtons(urlHash, 'syncing');

    try {
        const syncTracks = tracks.map((t, i) => {
            let artists = t.artists || [];
            if (!Array.isArray(artists)) artists = [{ name: String(artists) }];
            return {
                id: t.id || t.source_track_id || `wing_it_${i}`,
                name: t.name || t.track_name || 'Unknown',
                artists: artists.map(a => typeof a === 'string' ? { name: a } : a),
                album: typeof t.album === 'object' ? t.album : { name: t.album || t.album_name || '' },
                duration_ms: t.duration_ms || 0,
            };
        });

        const res = await fetch('/api/wing-it/sync', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ tracks: syncTracks, playlist_name: name })
        });
        const data = await res.json();

        if (data.error) {
            showToast(`Sync failed: ${data.error}`, 'error');
            updateYouTubeModalButtons(urlHash, 'discovered');
            return;
        }

        if (isLB) {
            const state = listenbrainzPlaylistStates[urlHash];
            if (state) state.syncPlaylistId = data.sync_playlist_id;
            startListenBrainzSyncPolling(urlHash, data.sync_playlist_id);
        } else {
            startYouTubeSyncPolling(urlHash, data.sync_playlist_id);
        }
    } catch (e) {
        showToast('Sync failed: ' + e.message, 'error');
        updateYouTubeModalButtons(urlHash, 'discovered');
    }
}

async function wingItDownload(tracks, playlistName, source = 'playlist', cardIdentifier = null, skipConfirm = false) {
    if (!tracks || tracks.length === 0) {
        showToast('No tracks to download', 'error');
        return;
    }

    if (!skipConfirm) {
        // Show choice: Download or Sync (for LB card button which doesn't have dropdown)
        const choice = await _showWingItChoiceDialog(tracks.length, source);
        if (!choice) return;

        if (choice === 'sync') {
            await _wingItSync(tracks, playlistName, source, cardIdentifier);
            return;
        }
    }

    // Normalize tracks to Spotify-compatible format
    const formattedTracks = tracks.map(t => {
        // Handle various artist formats
        let artists = [];
        if (t.artists) {
            if (Array.isArray(t.artists)) {
                artists = t.artists.map(a => typeof a === 'string' ? { name: a } : a);
            } else if (typeof t.artists === 'string') {
                artists = [{ name: t.artists }];
            }
        } else if (t.artist_name) {
            artists = [{ name: t.artist_name }];
        } else if (t.artist) {
            artists = [{ name: t.artist }];
        }
        if (artists.length === 0) artists = [{ name: 'Unknown' }];

        // Handle album
        let album = { name: '' };
        if (t.album) {
            album = typeof t.album === 'string' ? { name: t.album } : t.album;
        } else if (t.album_name) {
            album = { name: t.album_name };
        }

        return {
            id: t.id || t.source_track_id || `wing_it_${Date.now()}_${Math.random()}`,
            name: t.name || t.track_name || 'Unknown Track',
            artists: artists,
            duration_ms: t.duration_ms || 0,
            album: album,
        };
    });

    const virtualPlaylistId = `wing_it_${Date.now()}`;

    // Store wing_it flag BEFORE opening the modal
    youtubePlaylistStates[virtualPlaylistId] = {
        wing_it: true,
        tracks: formattedTracks,
    };

    await openDownloadMissingModalForYouTube(virtualPlaylistId, `⚡ ${playlistName}`, formattedTracks);

    // Pre-check the Force Download toggle
    setTimeout(() => {
        const forceToggle = document.getElementById(`force-download-all-${virtualPlaylistId}`);
        if (forceToggle && !forceToggle.checked) forceToggle.checked = true;
    }, 800);
}

function _showWingItChoiceDialog(trackCount, source) {
    return new Promise(resolve => {
        const overlay = document.createElement('div');
        overlay.className = 'modal-overlay';
        overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.7);z-index:10000;display:flex;align-items:center;justify-content:center;';
        const close = val => { overlay.remove(); resolve(val); };
        overlay.onclick = e => { if (e.target === overlay) close(null); };

        overlay.innerHTML = `
            <div class="smart-delete-modal">
                <div class="smart-delete-header">
                    <h3>⚡ Wing It</h3>
                    <button class="smart-delete-close">&times;</button>
                </div>
                <p class="smart-delete-desc">${trackCount} track${trackCount !== 1 ? 's' : ''} from ${source}. No metadata discovery — uses raw names. Failed tracks won't be added to wishlist.</p>
                <div class="smart-delete-options">
                    <button class="smart-delete-option" data-choice="download">
                        <div class="smart-delete-option-icon">⬇️</div>
                        <div class="smart-delete-option-info">
                            <div class="smart-delete-option-title" style="color:#4caf50">Download</div>
                            <div class="smart-delete-option-desc">Search and download each track using raw names.</div>
                        </div>
                    </button>
                    <button class="smart-delete-option" data-choice="sync">
                        <div class="smart-delete-option-icon">🔄</div>
                        <div class="smart-delete-option-info">
                            <div class="smart-delete-option-title" style="color:#64b5f6">Sync to Server</div>
                            <div class="smart-delete-option-desc">Mirror playlist and sync to your media server. Best-effort matching.</div>
                        </div>
                    </button>
                </div>
            </div>
        `;

        overlay.querySelectorAll('.smart-delete-option').forEach(btn => {
            btn.addEventListener('click', () => close(btn.dataset.choice));
        });
        overlay.querySelector('.smart-delete-close').addEventListener('click', () => close(null));
        const escH = e => { if (e.key === 'Escape') { document.removeEventListener('keydown', escH); close(null); } };
        document.addEventListener('keydown', escH);
        document.body.appendChild(overlay);
    });
}

async function _wingItSync(tracks, playlistName, source, cardIdentifier = null) {
    try {
        showToast('Syncing playlist to server...', 'info');

        // Format tracks for the sync endpoint
        const syncTracks = tracks.map((t, i) => {
            let artists = t.artists || [];
            if (!Array.isArray(artists)) artists = [{ name: String(artists) }];
            return {
                id: t.id || t.source_track_id || `wing_it_${i}`,
                name: t.name || t.track_name || 'Unknown',
                artists: artists.map(a => typeof a === 'string' ? { name: a } : a),
                album: typeof t.album === 'object' ? t.album : { name: t.album || t.album_name || '' },
                duration_ms: t.duration_ms || 0,
                artist_name: t.artist_name,
            };
        });

        const res = await fetch('/api/wing-it/sync', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ tracks: syncTracks, playlist_name: playlistName })
        });
        const data = await res.json();

        if (data.error) {
            showToast(`Sync failed: ${data.error}`, 'error');
            return;
        }

        // Show inline sync status on the card (same display as normal sync)
        const playlistId = cardIdentifier ? `discover-lb-playlist-${cardIdentifier}` : null;
        if (playlistId) {
            const statusDisplay = document.getElementById(`${playlistId}-sync-status`);
            if (statusDisplay) statusDisplay.style.display = 'block';
            // Disable sync/wing-it buttons during sync
            const syncBtn = document.getElementById(`${playlistId}-sync-btn`);
            if (syncBtn) { syncBtn.disabled = true; syncBtn.style.opacity = '0.5'; }
        }

        // Poll for sync progress — update inline display
        if (data.sync_playlist_id) {
            _pollWingItSyncProgress(data.sync_playlist_id, playlistName, playlistId);
        }

    } catch (e) {
        showToast('Sync failed: ' + e.message, 'error');
    }
}

function _pollWingItSyncProgress(syncPlaylistId, playlistName, cardPlaylistId) {
    const poll = setInterval(async () => {
        try {
            const res = await fetch(`/api/sync/status/${syncPlaylistId}`);
            const data = await res.json();

            // Update inline status display if we have a card
            if (cardPlaylistId && data.progress) {
                const p = data.progress;
                const total = p.total_tracks || p.total || 0;
                const matched = p.matched_tracks || p.matched || 0;
                const failed = p.failed_tracks || p.failed || 0;
                const totalEl = document.getElementById(`${cardPlaylistId}-sync-total`);
                const matchedEl = document.getElementById(`${cardPlaylistId}-sync-matched`);
                const failedEl = document.getElementById(`${cardPlaylistId}-sync-failed`);
                const pctEl = document.getElementById(`${cardPlaylistId}-sync-percentage`);
                if (totalEl) totalEl.textContent = total;
                if (matchedEl) matchedEl.textContent = matched;
                if (failedEl) failedEl.textContent = failed;
                if (pctEl) pctEl.textContent = total > 0 ? Math.round((matched / total) * 100) : 0;
            }

            if (data.status === 'finished' || data.status === 'complete' || data.status === 'error') {
                clearInterval(poll);
                const matched = data.progress?.matched_tracks || data.progress?.matched || 0;
                const total = data.progress?.total_tracks || data.progress?.total || 0;

                if (data.status === 'error') {
                    showToast(`Sync failed: ${data.error || 'Unknown error'}`, 'error');
                } else {
                    showToast(`⚡ Wing It sync complete — "${playlistName}" created on server (${matched}/${total} tracks matched)`, 'success');
                }

                // Update card status display to show completion
                if (cardPlaylistId) {
                    const statusLabel = document.querySelector(`#${cardPlaylistId}-sync-status .sync-status-label span:last-child`);
                    if (statusLabel) statusLabel.textContent = `Sync complete — ${matched}/${total} matched`;
                    const syncIcon = document.querySelector(`#${cardPlaylistId}-sync-status .sync-icon`);
                    if (syncIcon) syncIcon.textContent = '✓';
                }
            }
        } catch (e) { /* ignore poll errors */ }
    }, 2000);

    // Safety timeout
    setTimeout(() => clearInterval(poll), 180000);
}

async function _wingItFromModal(urlHash) {
    // Extract tracks from the discovery modal state — tracks can be in various locations
    const state = listenbrainzPlaylistStates[urlHash] || youtubePlaylistStates[urlHash] || {};
    const tracks = state.tracks || state.rawTracks || state.playlist?.tracks || [];
    const name = state.playlistName || state.name || state.playlist?.name || 'Playlist';
    const isTidal = state.is_tidal_playlist;
    const isQobuz = state.is_qobuz_playlist;
    const isLB = state.is_listenbrainz_playlist;
    const isBeatport = state.is_beatport_playlist;
    const isDeezer = state.is_deezer_playlist;
    const source = isLB ? 'ListenBrainz' : isTidal ? 'Tidal' : isQobuz ? 'Qobuz' : isDeezer ? 'Deezer' : isBeatport ? 'Beatport' : 'YouTube';

    if (!tracks.length) {
        showToast('No tracks available for Wing It', 'error');
        return;
    }

    const choice = await _showWingItChoiceDialog(tracks.length, source);
    if (!choice) return;

    if (choice === 'sync') {
        // Sync inline — keep modal open, show progress in modal
        showToast('Starting Wing It sync...', 'info');
        updateYouTubeModalButtons(urlHash, 'syncing');

        try {
            // Format and send sync request
            const syncTracks = tracks.map((t, i) => {
                let artists = t.artists || [];
                if (!Array.isArray(artists)) artists = [{ name: String(artists) }];
                return {
                    id: t.id || t.source_track_id || `wing_it_${i}`,
                    name: t.name || t.track_name || 'Unknown',
                    artists: artists.map(a => typeof a === 'string' ? { name: a } : a),
                    album: typeof t.album === 'object' ? t.album : { name: t.album || t.album_name || '' },
                    duration_ms: t.duration_ms || 0,
                };
            });

            const res = await fetch('/api/wing-it/sync', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ tracks: syncTracks, playlist_name: name })
            });
            const data = await res.json();

            if (data.error) {
                showToast(`Sync failed: ${data.error}`, 'error');
                updateYouTubeModalButtons(urlHash, 'discovered');
                return;
            }

            // Use the same sync polling as normal sync — works for any source
            if (isLB) {
                if (state) state.syncPlaylistId = data.sync_playlist_id;
                startListenBrainzSyncPolling(urlHash, data.sync_playlist_id);
            } else {
                startYouTubeSyncPolling(urlHash, data.sync_playlist_id);
            }
        } catch (e) {
            showToast('Sync failed: ' + e.message, 'error');
            updateYouTubeModalButtons(urlHash, 'discovered');
        }
        return;
    }

    // choice === 'download' — close modal and open download modal
    const modal = document.getElementById(`youtube-discovery-modal-${urlHash}`);
    if (modal) modal.remove();
    const overlay = document.getElementById(`youtube-discovery-overlay-${urlHash}`);
    if (overlay) overlay.remove();

    wingItDownload(tracks, name, source);
}

// `sourceLabel` is the explicit answer to "who made this playlist". the name of
// this function is a fossil - it serves every virtual playlist on the page - and
// the prefix sniffing below is a guess that DEFAULTS to YouTube. callers that know
// (a SoulSync station, a generated mix) pass the label and stop the guessing.
async function openDownloadMissingModalForYouTube(virtualPlaylistId, playlistName, spotifyTracks, artist = null, album = null, sourceLabel = null) {
    showLoadingOverlay('Loading playlist...');
    // Check if a process is already active for this virtual playlist
    if (activeDownloadProcesses[virtualPlaylistId]) {
        console.log(`Modal for ${virtualPlaylistId} already exists. Showing it.`);
        const process = activeDownloadProcesses[virtualPlaylistId];
        if (process.modalElement) {
            if (process.status === 'complete') {
                showToast('Showing previous results. Close this modal to start a new analysis.', 'info');
            }
            process.modalElement.style.display = 'flex';
        }
        if (typeof refreshOrganizePreferenceForDownloadModal === 'function') {
            await refreshOrganizePreferenceForDownloadModal(virtualPlaylistId);
        }
        hideLoadingOverlay(); // Hide overlay when reopening existing modal
        return;
    }

    console.log(`📥 Opening Download Missing Tracks modal for YouTube playlist: ${virtualPlaylistId}`);

    // Create virtual playlist object for compatibility with existing modal logic
    const virtualPlaylist = {
        id: virtualPlaylistId,
        name: playlistName,
        track_count: spotifyTracks.length
    };

    // Store the tracks in the cache for the modal to use
    playlistTrackCache[virtualPlaylistId] = spotifyTracks;
    currentPlaylistTracks = spotifyTracks;
    currentModalPlaylistId = virtualPlaylistId;

    let modal = document.createElement('div');
    modal.id = `download-missing-modal-${virtualPlaylistId}`;
    modal.className = 'download-missing-modal';
    modal.style.display = 'none';
    document.body.appendChild(modal);

    // Register the new process in our global state tracker using the same structure as Spotify
    activeDownloadProcesses[virtualPlaylistId] = {
        status: 'idle',
        modalElement: modal,
        poller: null,
        batchId: null,
        playlist: virtualPlaylist,
        tracks: spotifyTracks,
        artist: artist,  // ✅ Store artist context
        album: album     // ✅ Store album context
    };

    // Generate hero section with dynamic source detection
    const source = sourceLabel ? sourceLabel :
        /^(daily_mix_|release_radar|discovery_weekly|popular_picks|hidden_gems|listening_mix|discovery_shuffle|station_)/.test(virtualPlaylistId) ? 'SoulSync' :
        virtualPlaylistId.startsWith('beatport_') ? 'Beatport' :
        virtualPlaylistId.startsWith('tidal_') ? 'Tidal' :
            virtualPlaylistId.startsWith('listenbrainz_') ? 'ListenBrainz' :
                virtualPlaylistId.startsWith('spotify_public_') ? 'Spotify' :
                    virtualPlaylistId.startsWith('spotify:') ? 'Spotify' :
                        virtualPlaylistId.startsWith('discover_') ? 'SoulSync' :
                            virtualPlaylistId.startsWith('seasonal_') ? 'SoulSync' :
                                virtualPlaylistId.startsWith('spotify_library_') ? 'SoulSync' :
                                    virtualPlaylistId.startsWith('build_playlist_') ? 'SoulSync' :
                                        virtualPlaylistId.startsWith('decade_') ? 'SoulSync' :
                                            virtualPlaylistId === 'build_playlist_custom' ? 'SoulSync' :
                                                // a mirror's id is youtube_mirrored_<n>, not a youtube
                                                // playlist (#1910)
                                                virtualPlaylistId.startsWith('youtube_mirrored_') ? 'Playlist' :
                                                'YouTube';

    // Store metadata for discover download sidebar (will be added when Begin Analysis is clicked)
    if (source === 'SoulSync' || virtualPlaylistId.startsWith('discover_lb_') || virtualPlaylistId.startsWith('listenbrainz_') || virtualPlaylistId.startsWith('wing_it_')) {
        // Extract image URL from album context or first track's album cover
        let imageUrl = null;
        if (album && album.images && album.images.length > 0) {
            imageUrl = album.images[0].url;
        } else if (spotifyTracks && spotifyTracks.length > 0) {
            const firstTrack = spotifyTracks[0];
            if (firstTrack.album && firstTrack.album.images && firstTrack.album.images.length > 0) {
                imageUrl = firstTrack.album.images[0].url;
            }
        }
        // Store in process for later use when Begin Analysis is clicked
        activeDownloadProcesses[virtualPlaylistId].discoverMetadata = {
            imageUrl: imageUrl,
            type: album ? 'album' : 'playlist'  // ✅ Use 'album' if album context provided
        };
    }

    // CRITICAL FIX: Use album context for discover_album playlists
    const isDiscoverAlbum = virtualPlaylistId.startsWith('discover_album_') || virtualPlaylistId.startsWith('discover_cache_') || virtualPlaylistId.startsWith('seasonal_album_') || virtualPlaylistId.startsWith('spotify_library_');
    const heroContext = isDiscoverAlbum && album && artist ? {
        type: 'album',
        artist: {
            ...artist,
            name: artist.name,
            id: artist.id || artist.artist_id || null,
            source: artist.source || album.source || null,
            image_url: artist.image_url || null
        },
        album: {
            name: album.name,
            album_type: album.album_type || 'album',
            images: album.images || []
        },
        trackCount: spotifyTracks.length,
        playlistId: virtualPlaylistId
    } : {
        type: 'playlist',
        playlist: { name: playlistName, owner: source },
        trackCount: spotifyTracks.length,
        playlistId: virtualPlaylistId
    };

    // Use the exact same modal HTML structure as the existing Spotify modal
    modal.innerHTML = `
        <div class="download-missing-modal-content" data-context="playlist">
            <div class="download-missing-modal-header">
                ${generateDownloadModalHeroSection(heroContext)}
            </div>

            ${renderDownloadModalBody(virtualPlaylistId, spotifyTracks)}
            
            <div class="download-missing-modal-footer">
                <div class="download-phase-controls">
                    <div class="force-download-toggle-container" style="margin-bottom: 0px; display: flex; flex-direction: column; gap: 8px; align-items: flex-start;">
                        <label class="force-download-toggle">
                            <input type="checkbox" id="force-download-all-${virtualPlaylistId}">
                            <span>Force Download All</span>
                        </label>
                        ${isDiscoverAlbum ? '' : `<label class="force-download-toggle">
                            <input type="checkbox" id="playlist-folder-mode-${virtualPlaylistId}">
                            <span>Organize by Playlist (Downloads/Playlist/Artist - Track.ext)</span>
                        </label>`}
                        ${downloadModalQualityProfileSelectHtml(virtualPlaylistId)}
                    </div>
                    <p class="music-get-off-note" role="note">Getting music isn't part of your profile. You can still see what's here and what you already have. Ask your admin if you'd like it.</p>
                    <button class="download-control-btn primary" id="begin-analysis-btn-${virtualPlaylistId}" onclick="startMissingTracksProcess('${virtualPlaylistId}')">
                        Begin Analysis
                    </button>
                    <button class="download-control-btn" data-request-action id="add-to-wishlist-btn-${virtualPlaylistId}" onclick="addModalTracksToWishlist('${virtualPlaylistId}')" style="background-color: #9333ea; color: white;">
                        ${typeof wishlistAddLabel === 'function' ? wishlistAddLabel() : 'Add to Wishlist'}
                    </button>
                    <span class="music-asks-left" data-asks-left aria-live="polite"></span>
                    <button class="download-control-btn danger" id="cancel-all-btn-${virtualPlaylistId}" onclick="cancelAllOperations('${virtualPlaylistId}')" style="display: none;">
                        Cancel All
                    </button>
                </div>
                <div class="modal-close-section">
                    <button class="download-control-btn export" onclick="exportPlaylistAsM3U('${virtualPlaylistId}')">
                        📋 Export as M3U
                    </button>
                    <button class="download-control-btn secondary" onclick="closeDownloadMissingModal('${virtualPlaylistId}')">Close</button>
                </div>
            </div>
        </div>
    `;

    applyProgressiveTrackRendering(virtualPlaylistId, spotifyTracks.length);
    // Quality Profile selector for this acquisition (P1-01).
    void hydrateDownloadModalQualityProfileSelect(virtualPlaylistId);
    // a profile that asks first sees what's left of its limit (#2166)
    if (typeof window.fillMusicAsksLeft === 'function') window.fillMusicAsksLeft(modal);
    modal.style.display = 'flex';
    hideLoadingOverlay();
}

async function closeDownloadMissingModal(playlistId) {
    const process = activeDownloadProcesses[playlistId];
    if (!process) {
        // If somehow called without a process, try to find and remove the element
        const modal = document.getElementById(`download-missing-modal-${playlistId}`);
        if (modal && modal.parentElement) {
            modal.parentElement.removeChild(modal);
        }
        return;
    }

    // If the process is running, just hide the modal.
    // If it's idle, complete, or cancelled, perform a full cleanup.
    if (process.status === 'running') {
        console.log(`Hiding active download modal for playlist ${playlistId}.`);
        process.modalElement.style.display = 'none';

        // Track wishlist modal state changes
        if (playlistId === 'wishlist') {
            WishlistModalState.setUserClosed(); // User manually closed during processing
            console.log('📱 [Modal State] User manually closed wishlist modal during processing');
        }
    } else {
        console.log(`Closing and cleaning up download modal for playlist ${playlistId}.`);

        // Reset YouTube playlist phase to 'discovered' when modal is closed after completion
        if (playlistId.startsWith('youtube_')) {
            const urlHash = playlistId.replace('youtube_', '');
            updateYouTubeCardPhase(urlHash, 'discovered');
            // Also update mirrored playlist card if applicable
            if (urlHash.startsWith('mirrored_')) {
                updateMirroredCardPhase(urlHash, 'discovered');
            }

            // Update backend state to prevent rehydration issues on page refresh (similar to Tidal fix)
            try {
                const response = await fetch(`/api/youtube/update_phase/${urlHash}`, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json'
                    },
                    body: JSON.stringify({
                        phase: 'discovered'
                    })
                });

                if (response.ok) {
                    console.log(`✅ [Modal Close] Updated backend phase for YouTube playlist ${urlHash} to 'discovered'`);
                } else {
                    console.warn(`⚠️ [Modal Close] Failed to update backend phase for YouTube playlist ${urlHash}`);
                }
            } catch (error) {
                console.error(`❌ [Modal Close] Error updating backend phase for YouTube playlist ${urlHash}:`, error);
            }
        }

        // Reset Beatport chart phase to 'discovered' when modal is closed
        if (playlistId.startsWith('beatport_')) {
            const urlHash = playlistId.replace('beatport_', '');
            const state = youtubePlaylistStates[urlHash];

            if (state && state.is_beatport_playlist) {
                console.log(`🧹 [Modal Close] Processing Beatport chart close: playlistId="${playlistId}", urlHash="${urlHash}"`);

                const chartHash = state.beatport_chart_hash || urlHash;

                // Reset to discovered phase (unless download actually started and completed)
                if (state.phase !== 'download_complete') {
                    updateBeatportCardPhase(chartHash, 'discovered');
                    state.phase = 'discovered';

                    // Update Beatport chart state
                    if (beatportChartStates[chartHash]) {
                        beatportChartStates[chartHash].phase = 'discovered';
                    }

                    // Update backend state
                    try {
                        await fetch(`/api/beatport/charts/update-phase/${chartHash}`, {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ phase: 'discovered' })
                        });
                        console.log(`✅ [Modal Close] Updated backend phase for Beatport chart ${chartHash} to 'discovered'`);
                    } catch (error) {
                        console.error(`❌ [Modal Close] Error updating backend phase for Beatport chart ${chartHash}:`, error);
                    }
                }
            }
        }

        // Enhanced Tidal playlist state management (based on GUI sync.py patterns)
        if (playlistId.startsWith('tidal_')) {
            const tidalPlaylistId = playlistId.replace('tidal_', '');

            console.log(`🧹 [Modal Close] Processing Tidal playlist close: playlistId="${playlistId}", tidalPlaylistId="${tidalPlaylistId}"`);
            console.log(`🧹 [Modal Close] Current Tidal state:`, tidalPlaylistStates[tidalPlaylistId]);

            // Clear download-specific state but preserve discovery results (like GUI closeEvent)
            if (tidalPlaylistStates[tidalPlaylistId]) {
                const currentPhase = tidalPlaylistStates[tidalPlaylistId].phase;
                console.log(`🧹 [Modal Close] Current phase before reset: ${currentPhase}`);

                // Preserve discovery data for future use (like GUI modal behavior)
                const preservedData = {
                    playlist: tidalPlaylistStates[tidalPlaylistId].playlist,
                    discovery_results: tidalPlaylistStates[tidalPlaylistId].discovery_results,
                    spotify_matches: tidalPlaylistStates[tidalPlaylistId].spotify_matches,
                    discovery_progress: tidalPlaylistStates[tidalPlaylistId].discovery_progress,
                    convertedSpotifyPlaylistId: tidalPlaylistStates[tidalPlaylistId].convertedSpotifyPlaylistId
                };

                // Clear download-specific state 
                delete tidalPlaylistStates[tidalPlaylistId].download_process_id;
                delete tidalPlaylistStates[tidalPlaylistId].phase;

                // Restore preserved data and set to discovered phase
                Object.assign(tidalPlaylistStates[tidalPlaylistId], preservedData);
                tidalPlaylistStates[tidalPlaylistId].phase = 'discovered';

                console.log(`🧹 [Modal Close] Reset Tidal playlist ${tidalPlaylistId} - cleared download state, preserved discovery data`);
                console.log(`🧹 [Modal Close] New phase after reset: ${tidalPlaylistStates[tidalPlaylistId].phase}`);
            } else {
                console.error(`❌ [Modal Close] No Tidal state found for playlistId: ${tidalPlaylistId}`);
            }

            updateTidalCardPhase(tidalPlaylistId, 'discovered');
            console.log(`🔄 [Modal Close] Reset Tidal playlist ${tidalPlaylistId} to discovered phase`);
            console.log(`📝 [Modal Close] Expected button text for discovered phase: "${getActionButtonText('discovered')}"`);

            // Update backend state to prevent rehydration issues on page refresh
            try {
                const response = await fetch(`/api/tidal/update_phase/${tidalPlaylistId}`, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json'
                    },
                    body: JSON.stringify({
                        phase: 'discovered'
                    })
                });

                if (response.ok) {
                    console.log(`✅ [Modal Close] Updated backend phase for Tidal playlist ${tidalPlaylistId} to 'discovered'`);
                } else {
                    console.warn(`⚠️ [Modal Close] Failed to update backend phase for Tidal playlist ${tidalPlaylistId}`);
                }
            } catch (error) {
                console.error(`❌ [Modal Close] Error updating backend phase for Tidal playlist ${tidalPlaylistId}:`, error);
            }
        }

        // Reset ListenBrainz playlist phase to 'discovered' when modal is closed
        if (playlistId.startsWith('listenbrainz_')) {
            const playlistMbid = playlistId.replace('listenbrainz_', '');

            console.log(`🧹 [Modal Close] Processing ListenBrainz playlist close: playlistId="${playlistId}", mbid="${playlistMbid}"`);

            // Clear download-specific state but preserve discovery results
            if (listenbrainzPlaylistStates[playlistMbid]) {
                const currentPhase = listenbrainzPlaylistStates[playlistMbid].phase;
                console.log(`🧹 [Modal Close] Current phase before reset: ${currentPhase}`);

                // Reset to discovered phase (unless download actually completed successfully)
                if (currentPhase !== 'download_complete') {
                    // Clear download-specific fields
                    delete listenbrainzPlaylistStates[playlistMbid].download_process_id;
                    delete listenbrainzPlaylistStates[playlistMbid].convertedSpotifyPlaylistId;

                    // Set back to discovered
                    listenbrainzPlaylistStates[playlistMbid].phase = 'discovered';

                    // Update backend state
                    try {
                        await fetch(`/api/listenbrainz/update-phase/${playlistMbid}`, {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ phase: 'discovered' })
                        });
                        console.log(`✅ [Modal Close] Updated backend phase for ListenBrainz playlist ${playlistMbid} to 'discovered'`);
                    } catch (error) {
                        console.error(`❌ [Modal Close] Error updating backend phase for ListenBrainz playlist ${playlistMbid}:`, error);
                    }

                    console.log(`🔄 [Modal Close] Reset ListenBrainz playlist ${playlistMbid} to discovered phase`);
                }
            } else {
                console.error(`❌ [Modal Close] No ListenBrainz state found for mbid: ${playlistMbid}`);
            }
        }

        // Reset Spotify Public playlist phase to 'discovered' when modal is closed
        if (playlistId.startsWith('spotify_public_')) {
            const spUrlHash = playlistId.replace('spotify_public_', '');

            console.log(`🧹 [Modal Close] Processing Spotify Public playlist close: playlistId="${playlistId}", urlHash="${spUrlHash}"`);

            if (spotifyPublicPlaylistStates[spUrlHash]) {
                const currentPhase = spotifyPublicPlaylistStates[spUrlHash].phase;
                console.log(`🧹 [Modal Close] Current phase before reset: ${currentPhase}`);

                const preservedData = {
                    playlist: spotifyPublicPlaylistStates[spUrlHash].playlist,
                    discovery_results: spotifyPublicPlaylistStates[spUrlHash].discovery_results,
                    spotify_matches: spotifyPublicPlaylistStates[spUrlHash].spotify_matches,
                    discovery_progress: spotifyPublicPlaylistStates[spUrlHash].discovery_progress,
                    convertedSpotifyPlaylistId: spotifyPublicPlaylistStates[spUrlHash].convertedSpotifyPlaylistId
                };

                delete spotifyPublicPlaylistStates[spUrlHash].download_process_id;
                delete spotifyPublicPlaylistStates[spUrlHash].phase;

                Object.assign(spotifyPublicPlaylistStates[spUrlHash], preservedData);
                spotifyPublicPlaylistStates[spUrlHash].phase = 'discovered';

                console.log(`🧹 [Modal Close] Reset Spotify Public playlist ${spUrlHash} - cleared download state, preserved discovery data`);
            }

            updateSpotifyPublicCardPhase(spUrlHash, 'discovered');

            try {
                await fetch(`/api/spotify-public/update_phase/${spUrlHash}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ phase: 'discovered' })
                });
                console.log(`✅ [Modal Close] Updated backend phase for Spotify Public playlist ${spUrlHash} to 'discovered'`);
            } catch (error) {
                console.error(`❌ [Modal Close] Error updating backend phase for Spotify Public playlist ${spUrlHash}:`, error);
            }
        }

        // Reset Deezer playlist phase to 'discovered' when modal is closed
        if (playlistId.startsWith('deezer_')) {
            const deezerPlaylistId = playlistId.replace('deezer_', '');

            console.log(`🧹 [Modal Close] Processing Deezer playlist close: playlistId="${playlistId}", deezerPlaylistId="${deezerPlaylistId}"`);

            if (deezerPlaylistStates[deezerPlaylistId]) {
                const currentPhase = deezerPlaylistStates[deezerPlaylistId].phase;
                console.log(`🧹 [Modal Close] Current phase before reset: ${currentPhase}`);

                const preservedData = {
                    playlist: deezerPlaylistStates[deezerPlaylistId].playlist,
                    discovery_results: deezerPlaylistStates[deezerPlaylistId].discovery_results,
                    spotify_matches: deezerPlaylistStates[deezerPlaylistId].spotify_matches,
                    discovery_progress: deezerPlaylistStates[deezerPlaylistId].discovery_progress,
                    convertedSpotifyPlaylistId: deezerPlaylistStates[deezerPlaylistId].convertedSpotifyPlaylistId
                };

                delete deezerPlaylistStates[deezerPlaylistId].download_process_id;
                delete deezerPlaylistStates[deezerPlaylistId].phase;

                Object.assign(deezerPlaylistStates[deezerPlaylistId], preservedData);
                deezerPlaylistStates[deezerPlaylistId].phase = 'discovered';

                console.log(`🧹 [Modal Close] Reset Deezer playlist ${deezerPlaylistId} - cleared download state, preserved discovery data`);
            }

            updateDeezerCardPhase(deezerPlaylistId, 'discovered');

            try {
                await fetch(`/api/deezer/update_phase/${deezerPlaylistId}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ phase: 'discovered' })
                });
                console.log(`✅ [Modal Close] Updated backend phase for Deezer playlist ${deezerPlaylistId} to 'discovered'`);
            } catch (error) {
                console.error(`❌ [Modal Close] Error updating backend phase for Deezer playlist ${deezerPlaylistId}:`, error);
            }
        }

        // Clear wishlist modal state when modal is fully closed
        if (playlistId === 'wishlist') {
            WishlistModalState.clear(); // Clear all tracking since modal is fully closed
            console.log('📱 [Modal State] Cleared wishlist modal state on full close');
        }

        // Clean up artist download if this is an artist album playlist
        if (playlistId.startsWith('artist_album_')) {
            console.log(`🧹 [MODAL CLOSE] Cleaning up artist download for completed modal: ${playlistId}`);
            cleanupArtistDownload(playlistId);
            console.log(`✅ [MODAL CLOSE] Artist download cleanup completed for: ${playlistId}`);
        }

        // Clean up search download if this is an enhanced search playlist
        if (playlistId.startsWith('enhanced_search_')) {
            console.log(`🧹 [MODAL CLOSE] Cleaning up search download for completed modal: ${playlistId}`);
            cleanupSearchDownload(playlistId);
            console.log(`✅ [MODAL CLOSE] Search download cleanup completed for: ${playlistId}`);
        }

        // Clean up Beatport download if this is a beatport chart or release playlist
        if (playlistId.startsWith('beatport_chart_') || playlistId.startsWith('beatport_release_')) {
            console.log(`🧹 [MODAL CLOSE] Cleaning up Beatport download for completed modal: ${playlistId}`);
            cleanupBeatportDownload(playlistId);
            console.log(`✅ [MODAL CLOSE] Beatport download cleanup completed for: ${playlistId}`);
        }

        // Remove from discover download sidebar if this is a discover page download
        if (discoverDownloads && discoverDownloads[playlistId]) {
            console.log(`🧹 [MODAL CLOSE] Removing discover download bubble: ${playlistId}`);
            removeDiscoverDownload(playlistId);
            console.log(`✅ [MODAL CLOSE] Discover download bubble removed for: ${playlistId}`);
        }

        // Automatic cleanup and server operations after successful downloads
        await handlePostDownloadAutomation(playlistId, process);

        // awaited: it deletes the process by id after a network call, so a
        // caller opening a fresh run for the same album right after this
        // close would otherwise have its new process deleted from under it
        await cleanupDownloadProcess(playlistId);
    }
}

/**
 * Extract unique album cover images from tracks
 */
function extractUniqueCoverImages(tracks, maxCovers = 20) {
    const uniqueCovers = new Set();
    const covers = [];

    for (const track of tracks) {
        if (covers.length >= maxCovers) break;

        let coverUrl = null;
        let spotifyData = track.spotify_data;

        // Parse spotify_data if it's a string
        if (typeof spotifyData === 'string') {
            try {
                spotifyData = JSON.parse(spotifyData);
            } catch (e) {
                continue;
            }
        }

        // Extract cover URL
        coverUrl = spotifyData?.album?.images?.[0]?.url;

        // Add to list if unique and valid
        if (coverUrl && !uniqueCovers.has(coverUrl)) {
            uniqueCovers.add(coverUrl);
            covers.push(coverUrl);
        }
    }

    return covers;
}

/**
 * Shuffle array using Fisher-Yates algorithm
 */
function shuffleArray(array) {
    const shuffled = [...array];
    for (let i = shuffled.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [shuffled[i], shuffled[j]] = [shuffled[j], shuffled[i]];
    }
    return shuffled;
}

/**
 * Generate mosaic grid background HTML with continuous scrolling rows
 */
function generateMosaicBackground(coverUrls) {
    // If less than 3 covers, use gradient fallback
    if (!coverUrls || coverUrls.length < 3) {
        return `
            <div class="wishlist-mosaic-fallback"></div>
            <div class="wishlist-mosaic-overlay"></div>
        `;
    }

    // Cap covers per row to 15 for GPU performance (avoids hundreds of tiles)
    if (coverUrls.length > 15) {
        coverUrls = coverUrls.slice(0, 15);
    }

    const rows = 4;
    let mosaicHTML = '<div class="wishlist-mosaic-background">';

    // Calculate scroll speed based on number of images
    // More images = longer duration to maintain consistent visual speed
    // Minimum 40s to prevent scrolling too fast
    const scrollSpeed = Math.max(40, coverUrls.length * 2);

    for (let row = 0; row < rows; row++) {
        const isEvenRow = row % 2 === 0;
        const direction = isEvenRow ? 'left' : 'right';

        // Randomize order for each row
        const shuffledCovers = shuffleArray(coverUrls);

        // Create row wrapper
        mosaicHTML += `<div class="wishlist-mosaic-row-wrapper">`;
        mosaicHTML += `<div class="wishlist-mosaic-row scroll-${direction}" style="--speed: ${scrollSpeed}s;">`;

        // Generate tiles - duplicate 2 times for smooth infinite scroll
        for (let duplicate = 0; duplicate < 2; duplicate++) {
            for (let i = 0; i < shuffledCovers.length; i++) {
                const coverUrl = shuffledCovers[i];
                mosaicHTML += `
                    <div class="wishlist-mosaic-tile">
                        <div class="wishlist-mosaic-image" style="background-image: url('${coverUrl}');"></div>
                    </div>
                `;
            }
        }

        mosaicHTML += '</div>'; // Close row
        mosaicHTML += '</div>'; // Close wrapper
    }

    mosaicHTML += '</div>';
    mosaicHTML += '<div class="wishlist-mosaic-overlay"></div>'; // Dark overlay for readability

    return mosaicHTML;
}

/**
 * Open wishlist overview modal showing category breakdown
 * This is the NEW entry point for wishlist from dashboard
 */

function startWishlistCountdownTimer(currentCycle, initialSeconds) {
    // Clear any existing interval
    if (wishlistCountdownInterval) {
        clearInterval(wishlistCountdownInterval);
    }

    let remainingSeconds = initialSeconds;
    const nextCycleText = currentCycle === 'albums' ? 'Albums/EPs' : 'Singles';

    wishlistCountdownInterval = setInterval(async () => {
        remainingSeconds--;

        // Check if auto-processing has started (every 2 seconds to avoid overwhelming backend)
        if (remainingSeconds % 2 === 0 || remainingSeconds <= 0) {
            // Use WebSocket data if available, otherwise fall back to HTTP
            if (socketConnected && _lastWishlistStats) {
                const data = _lastWishlistStats;
                if (data.is_auto_processing) {
                    if (!_wishlistAutoProcessingNotified) {
                        navigateToPage('active-downloads');
                        showToast('Wishlist auto-processing started. View progress in Download Manager.', 'info');
                        _wishlistAutoProcessingNotified = true;
                    }
                    return;
                }
                if (remainingSeconds <= 0) {
                    remainingSeconds = data.next_run_in_seconds || 0;
                    const timerElement = document.getElementById('wishlist-next-auto-timer');
                    if (timerElement) {
                        const countdownText = formatCountdownTime(remainingSeconds);
                        timerElement.textContent = `${nextCycleText}${countdownText ? ' in ' + countdownText : ''}`;
                    }
                }
            } else {
                try {
                    const response = await fetch('/api/wishlist/stats');
                    const data = await response.json();

                    // Auto-processing started: stop the countdown and notify (once).
                    // This used to call closeWishlistOverviewModal(); the overview
                    // modal is gone, but that call's clearInterval was the part doing
                    // the work — `return` below only ends this tick, not the interval.
                    if (data.is_auto_processing) {
                        if (!_wishlistAutoProcessingNotified) {
                            if (wishlistCountdownInterval) {
                                clearInterval(wishlistCountdownInterval);
                                wishlistCountdownInterval = null;
                            }
                            showToast('Wishlist auto-processing started. View progress in Download Manager.', 'info');
                            _wishlistAutoProcessingNotified = true;
                        }
                        return; // Exit interval
                    }

                    // Update remaining seconds if timer expired
                    if (remainingSeconds <= 0) {
                        remainingSeconds = data.next_run_in_seconds || 0;

                        // Also update cycle in case it changed
                        const newCycle = data.current_cycle || 'albums';
                        const newCycleText = newCycle === 'albums' ? 'Albums/EPs' : 'Singles';

                        const timerElement = document.getElementById('wishlist-next-auto-timer');
                        if (timerElement) {
                            const countdownText = formatCountdownTime(remainingSeconds);
                            timerElement.textContent = `${newCycleText}${countdownText ? ' in ' + countdownText : ''}`;
                        }
                    }
                } catch (error) {
                    console.debug('Error updating wishlist countdown:', error);
                }
            } // end else (HTTP fallback)
        }

        // Always update the display countdown
        const timerElement = document.getElementById('wishlist-next-auto-timer');
        if (timerElement) {
            const countdownText = formatCountdownTime(remainingSeconds);
            timerElement.textContent = `${nextCycleText}${countdownText ? ' in ' + countdownText : ''}`;
        }
    }, 1000); // Update every second
}


// ── #874: Wishlist ignore-list ("Ignored") modal ────────────────────────
// Tracks the user removed from the wishlist or cancelled mid-download are
// auto-skipped (not re-queued) until they expire. This modal lets the user
// see what's currently ignored and lift the skip (un-ignore / clear all).

async function openWishlistIgnoreModal() {
    let modal = document.getElementById('wishlist-ignore-modal');
    if (modal) modal.remove();
    modal = document.createElement('div');
    modal.id = 'wishlist-ignore-modal';
    modal.className = 'modal-overlay';
    modal.style.cssText = 'display:flex;position:fixed;inset:0;z-index:10050;align-items:center;justify-content:center;background:rgba(0,0,0,0.6);';
    modal.innerHTML = `
        <div class="playlist-modal-content" style="max-width:560px;width:90%;max-height:80vh;display:flex;flex-direction:column;">
            <div class="playlist-modal-header">
                <h2 style="margin:0;">🚫 Ignored Tracks</h2>
                <button class="playlist-modal-btn playlist-modal-btn-secondary" onclick="closeWishlistIgnoreModal()">Close</button>
            </div>
            <p style="opacity:0.7;font-size:13px;margin:8px 16px 0;">Removed or cancelled tracks are skipped by auto-download until they expire. Un-ignore to allow auto-download again (you can always download manually).</p>
            <div id="wishlist-ignore-list" class="playlist-tracks-scroll" style="flex:1;overflow-y:auto;padding:12px 16px;">
                <div class="loading-indicator">Loading...</div>
            </div>
            <div class="playlist-modal-footer">
                <div class="playlist-modal-footer-left">
                    <button id="wishlist-ignore-clear-btn" class="playlist-modal-btn playlist-modal-btn-danger" onclick="clearWishlistIgnoreList()" style="display:none;">Clear All</button>
                </div>
            </div>
        </div>`;
    document.body.appendChild(modal);
    modal.addEventListener('click', (e) => { if (e.target === modal) closeWishlistIgnoreModal(); });
    await loadWishlistIgnoreList();
}

function closeWishlistIgnoreModal() {
    const modal = document.getElementById('wishlist-ignore-modal');
    if (modal) modal.remove();
}

async function loadWishlistIgnoreList() {
    const list = document.getElementById('wishlist-ignore-list');
    const clearBtn = document.getElementById('wishlist-ignore-clear-btn');
    if (!list) return;
    try {
        const resp = await fetch('/api/wishlist/ignore-list');
        const data = await resp.json();
        const entries = (data && data.entries) || [];
        if (clearBtn) clearBtn.style.display = entries.length ? '' : 'none';
        if (!entries.length) {
            list.innerHTML = '<div class="playlist-empty-state" style="text-align:center;opacity:0.6;padding:30px 0;">🎉<br><br>Nothing ignored.</div>';
            return;
        }
        const ttl = (data && data.ttl_days) || 30;
        list.innerHTML = entries.map(e => {
            const title = escapeHtml(e.track_name || e.track_id || 'Unknown');
            const artist = escapeHtml(e.artist_name || '');
            const reason = e.reason === 'cancelled' ? 'Cancelled' : 'Removed';
            const tid = escapeHtml(String(e.track_id || ''));
            return `<div class="wishlist-ignore-row" style="display:flex;align-items:center;gap:10px;padding:8px 4px;border-bottom:1px solid rgba(255,255,255,0.06);">
                <div style="flex:1;min-width:0;">
                    <div style="font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${title}</div>
                    <div style="opacity:0.6;font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${artist}${artist ? ' · ' : ''}${reason} · skips ${ttl}d</div>
                </div>
                <button class="playlist-modal-btn playlist-modal-btn-secondary" style="flex-shrink:0;" data-track-id="${tid}" onclick="unignoreWishlistTrack(this.dataset.trackId)">Un-ignore</button>
            </div>`;
        }).join('');
    } catch (err) {
        list.innerHTML = '<div class="playlist-empty-state" style="text-align:center;opacity:0.6;padding:30px 0;">Error loading ignored tracks</div>';
    }
}

async function unignoreWishlistTrack(trackId) {
    if (!trackId) return;
    try {
        const resp = await fetch('/api/wishlist/ignore-list/remove', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track_id: trackId }),
        });
        const data = await resp.json();
        if (data && data.success) {
            showToast('Track un-ignored — it can be auto-downloaded again.', 'success');
            await loadWishlistIgnoreList();
        } else {
            showToast(`Un-ignore failed: ${(data && data.error) || 'unknown'}`, 'error');
        }
    } catch (err) {
        showToast(`Un-ignore failed: ${err.message}`, 'error');
    }
}

async function clearWishlistIgnoreList() {
    if (!await showConfirmDialog({
        title: 'Clear Ignored List',
        message: 'Allow all currently-ignored tracks to be auto-downloaded again?',
        confirmText: 'Clear All',
        cancelText: 'Cancel',
    })) return;
    try {
        const resp = await fetch('/api/wishlist/ignore-list/clear', { method: 'POST' });
        const data = await resp.json();
        if (data && data.success) {
            showToast(`Cleared ${data.cleared || 0} ignored track(s).`, 'success');
            await loadWishlistIgnoreList();
        } else {
            showToast(`Clear failed: ${(data && data.error) || 'unknown'}`, 'error');
        }
    } catch (err) {
        showToast(`Clear failed: ${err.message}`, 'error');
    }
}

async function cleanupWishlistOverview() {
    console.log('🧹 cleanupWishlistOverview() called');

    if (!await showConfirmDialog({ title: 'Cleanup Wishlist', message: 'This will remove all tracks from the wishlist that already exist in your library. Continue?' })) {
        return;
    }

    try {
        showLoadingOverlay('Cleaning up wishlist...');

        const response = await fetch('/api/wishlist/cleanup', {
            method: 'POST'
        });

        const result = await response.json();

        if (result.success) {
            const removedCount = result.removed_count || 0;

            if (result.remaining_count > 0) {
                // one run is bounded on big wishlists (#2625): the server says what is left
                showToast(result.message, removedCount > 0 ? 'success' : 'info');
            } else if (removedCount > 0) {
                showToast(`Cleanup complete! Removed ${removedCount} tracks that already exist in your library`, 'success');
            } else {
                showToast('No tracks needed to be removed', 'info');
            }

            // Check if wishlist is now empty
            const statsResponse = await fetch('/api/wishlist/stats');
            const statsData = await statsResponse.json();

            // The wishlist page is a React route now, so it cannot be refreshed
            // by calling the old initializer — that would repaint markup nobody
            // is looking at. Announce the change instead; the page listens.
            notifyWishlistChanged();
            if (statsData.total === 0) {
                await updateWishlistCount();
            }
        } else {
            showToast(`Failed to cleanup wishlist: ${result.error || 'Unknown error'}`, 'error');
        }

        hideLoadingOverlay();

    } catch (error) {
        console.error('Error cleaning up wishlist:', error);
        showToast(`Failed to cleanup wishlist: ${error.message}`, 'error');
        hideLoadingOverlay();
    }
}

async function clearEntireWishlist() {
    console.log('🗑️ clearEntireWishlist() called');

    if (!await showConfirmDialog({ title: 'Clear Wishlist', message: 'Remove all wishlist entries? Artists without files or a watchlist entry will disappear from Library. Existing files are kept. A manual Sync & Download can request these tracks again.', confirmText: 'Clear All', destructive: true })) {
        console.log('User cancelled confirmation');
        return;
    }

    console.log('User confirmed, proceeding with clear...');

    try {
        showLoadingOverlay('Clearing wishlist...');
        console.log('Loading overlay shown');

        const response = await fetch('/api/wishlist/clear', {
            method: 'POST'
        });
        console.log('API response received:', response.status);

        const result = await response.json();
        console.log('Clear wishlist response:', result);

        hideLoadingOverlay();
        console.log('Loading overlay hidden');

        if (result.success) {
            console.log('Clear was successful, showing toast...');
            showToast('Wishlist cleared successfully', 'success');

            console.log('Updating wishlist button count...');
            await updateWishlistCount();

            console.log('Refreshing wishlist page...');
            wishlistPageState.isInitialized = false;
            notifyWishlistChanged();
        } else {
            console.error('Clear failed:', result.error);
            showToast(`Failed to clear wishlist: ${result.error || 'Unknown error'}`, 'error');
        }

    } catch (error) {
        console.error('Error clearing wishlist:', error);
        hideLoadingOverlay();
        showToast(`Failed to clear wishlist: ${error.message}`, 'error');
    }
}



// Tell the (React) wishlist page its data moved under it. Mirrors the
// ss:watchlist-scan bridge: module-scoped vanilla state cannot be read from a
// module, so the vanilla side announces and the page reacts.
function notifyWishlistChanged() {
    window.dispatchEvent(new CustomEvent('ss:wishlist-changed'));
}


/**
 * The rows of a wishlist batch already running, from the batch itself (#1982).
 * Reopening one fetched the wishlist again by the batch's cycle, but a
 * playlist run's cycle is "playlist", which no wishlist track is, and an
 * auto run's cycle may have moved on: the modal opened with 0 tracks and an
 * empty table while 32 downloaded. Each task keeps its row's index, so a row
 * sits where the status poll looks for it. null when the batch has no tasks
 * yet (still analysing).
 */
async function _wishlistBatchTracks(batchId) {
    try {
        const response = await fetch(`/api/playlists/${encodeURIComponent(batchId)}/download_status`);
        if (!response.ok) return null;
        const data = await response.json();
        const tasks = Array.isArray(data.tasks) ? data.tasks : [];
        if (!tasks.length) return null;
        const tracks = [];
        tasks.forEach(task => {
            const i = Number(task.track_index);
            if (!Number.isInteger(i) || i < 0) return;
            const ti = task.track_info || {};
            const artist = ti.artist || ti.artist_name || '';
            tracks[i] = {
                ...ti,
                name: ti.name || ti.track_name || ti.title || 'Unknown track',
                artists: Array.isArray(ti.artists) && ti.artists.length ? ti.artists : (artist ? [artist] : []),
            };
        });
        for (let i = 0; i < tracks.length; i++) {
            if (!tracks[i]) tracks[i] = { name: '…', artists: [] };
        }
        return tracks.length ? tracks : null;
    } catch (e) {
        console.warn('wishlist batch tracks unavailable', e);
        return null;
    }
}

async function openDownloadMissingWishlistModal(category = null, selectedTrackIds = null, batchId = null) {
    showLoadingOverlay('Loading wishlist...');
    const playlistId = "wishlist"; // Use a consistent ID for wishlist

    // Check if a process is already active for the wishlist
    if (activeDownloadProcesses[playlistId]) {
        console.log(`Modal for wishlist already exists. Showing it.`);
        const process = activeDownloadProcesses[playlistId];
        if (process.modalElement) {
            // Show helpful message if it's a completed process
            if (process.status === 'complete') {
                showToast('Showing previous results. Close this modal to start a new analysis.', 'info');
            }
            process.modalElement.style.display = 'flex';
            WishlistModalState.setVisible(); // Track that modal is now visible
        }
        hideLoadingOverlay(); // Always hide overlay before returning
        return; // Don't create a new one
    }

    console.log(`📥 Opening Download Missing Tracks modal for wishlist${category ? ' (' + category + ')' : ''}`);

    // Store category in global state for when process starts
    window.currentWishlistCategory = category;

    // Fetch actual wishlist tracks from the server
    let tracks = batchId ? await _wishlistBatchTracks(batchId) : null;
    // only the wishlist's own categories filter it; a playlist run's
    // "playlist" cycle matched no track at all (#1982)
    if (category !== 'albums' && category !== 'singles') category = null;
    if (!tracks) try {
        // Build API URL with optional category filter
        const apiUrl = category ? `/api/wishlist/tracks?category=${category}` : '/api/wishlist/tracks';

        const response = await fetch('/api/wishlist/count');
        const countData = await response.json();
        if (countData.count === 0) {
            showToast('Wishlist is empty. No tracks to download.', 'info');
            hideLoadingOverlay();
            return;
        }

        // Fetch the actual wishlist tracks for display (filtered by category if specified)
        const tracksResponse = await fetch(apiUrl);
        if (!tracksResponse.ok) {
            throw new Error('Failed to fetch wishlist tracks');
        }
        const tracksData = await tracksResponse.json();
        tracks = tracksData.tracks || [];

        // Filter to only selected tracks if user made a selection
        if (selectedTrackIds && selectedTrackIds.size > 0) {
            tracks = tracks.filter(t => selectedTrackIds.has(t.id) || selectedTrackIds.has(t.spotify_track_id));
            console.log(`📥 Filtered to ${tracks.length} selected tracks (from ${tracksData.tracks?.length || 0} total)`);
        }

    } catch (error) {
        showToast(`Failed to fetch wishlist data: ${error.message}`, 'error');
        hideLoadingOverlay();
        return;
    }

    currentPlaylistTracks = tracks;
    currentModalPlaylistId = playlistId;

    let modal = document.createElement('div');
    modal.id = `download-missing-modal-${playlistId}`; // Unique ID
    modal.className = 'download-missing-modal'; // Use class for styling
    modal.style.display = 'none'; // Start hidden
    document.body.appendChild(modal);

    // Register the new process in our global state tracker
    activeDownloadProcesses[playlistId] = {
        status: 'idle', // idle, running, complete, cancelled
        modalElement: modal,
        poller: null,
        batchId: null,
        playlist: { id: playlistId, name: "Wishlist" }, // Create a pseudo-playlist object
        tracks: tracks
    };

    // Generate hero section for wishlist context
    const heroContext = {
        type: 'wishlist',
        trackCount: tracks.length,
        playlistId: playlistId
    };

    modal.innerHTML = `
        <div class="download-missing-modal-content" data-context="wishlist">
            <div class="download-missing-modal-header">
                ${generateDownloadModalHeroSection(heroContext)}
            </div>

            <div class="download-missing-modal-body">
                <div class="download-progress-section">
                    <div class="progress-item">
                        <div class="progress-label">
                            🔍 Library Analysis
                            <span id="analysis-progress-text-${playlistId}">Ready to start</span>
                        </div>
                        <div class="progress-bar">
                            <div class="progress-fill analysis" id="analysis-progress-fill-${playlistId}"></div>
                        </div>
                    </div>
                    <div class="progress-item">
                        <div class="progress-label">
                            ⏬ Downloads
                            <span id="download-progress-text-${playlistId}">Waiting for analysis</span>
                        </div>
                        <div class="progress-bar">
                            <div class="progress-fill download" id="download-progress-fill-${playlistId}"></div>
                        </div>
                    </div>
                </div>
                
                <div class="download-tracks-section">
                    <div class="download-tracks-header">
                        <h3 class="download-tracks-title">📋 Track Analysis & Download Status</h3>
                    </div>
                    <div class="download-tracks-table-container">
                        <table class="download-tracks-table">
                            <!-- fixed layout sizes columns from here: the name takes the room, the rest stay put -->
                            <colgroup>
                                <col class="dmt-col-num"><col><col class="dmt-col-artist">
                                <col class="dmt-col-status"><col class="dmt-col-status"><col class="dmt-col-actions">
                            </colgroup>
                            <thead>
                                <tr>
                                    <th>#</th>
                                    <th>Track</th>
                                    <th>Artist</th>
                                    <th>Library Match</th>
                                    <th>Download Status</th>
                                    <th>Actions</th>
                                </tr>
                            </thead>
                            <tbody id="download-tracks-tbody-${playlistId}">
                                ${tracks.map((track, index) => `
                                    <tr data-track-index="${index}">
                                        <td class="track-number">${index + 1}</td>
                                        <td class="track-name" title="${escapeHtml(track.name)}">${renderModalTrackPlayButton(playlistId, index)}${renderModalTrackPlaylistButton(playlistId, index)}<span class="track-name-text">${escapeHtml(track.name)}</span></td>
                                        <td class="track-artist" title="${escapeHtml(formatArtists(track.artists))}">${escapeHtml(formatArtists(track.artists))}</td>
                                        <td class="track-match-status match-checking" id="match-${playlistId}-${index}">🔍 Pending</td>
                                        <td class="track-download-status" id="download-${playlistId}-${index}">-</td>
                                        <td class="track-actions" id="actions-${playlistId}-${index}">-</td>
                                    </tr>
                                `).join('')}
                            </tbody>
                        </table>
                    </div>
                </div>
            </div>
            
            <div class="download-missing-modal-footer">
                <div class="download-phase-controls">
                    <div class="force-download-toggle-container" style="margin-bottom: 0px;">
                        <label class="force-download-toggle">
                            <input type="checkbox" id="force-download-all-${playlistId}">
                            <span>Force Download All</span>
                        </label>
                        ${typeof downloadModalLidarrWholeAlbumHtml === 'function' ? downloadModalLidarrWholeAlbumHtml(playlistId) : ''}
                    </div>
                    <button class="download-control-btn primary" id="begin-analysis-btn-${playlistId}" onclick="startWishlistMissingTracksProcess('${playlistId}')">
                        Begin Analysis
                    </button>
                    <button class="download-control-btn danger" id="cancel-all-btn-${playlistId}" onclick="cancelAllOperations('${playlistId}')" style="display: none;">
                        Cancel All
                    </button>
                    <button class="download-control-btn secondary" id="cleanup-wishlist-btn-${playlistId}" onclick="cleanupWishlist('${playlistId}')" style="margin-left: 10px;">
                        🧹 Cleanup Wishlist
                    </button>
                    <button class="download-control-btn danger" id="clear-wishlist-btn-${playlistId}" onclick="clearWishlist('${playlistId}')" style="margin-left: 10px;">
                        🗑️ Clear Wishlist
                    </button>
                </div>
                <div class="modal-close-section">
                    <button class="download-control-btn secondary" onclick="closeDownloadMissingModal('${playlistId}')">Close</button>
                </div>
            </div>
        </div>
    `;

    applyProgressiveTrackRendering(playlistId, tracks.length);
    if (typeof hydrateDownloadModalLidarrWholeAlbum === 'function') {
        hydrateDownloadModalLidarrWholeAlbum(playlistId);
    }
    modal.style.display = 'flex';
    hideLoadingOverlay();
    WishlistModalState.setVisible(); // Track that new wishlist modal is now visible
}

async function startWishlistMissingTracksProcess(playlistId) {
    const process = activeDownloadProcesses[playlistId];
    if (!process) return;

    console.log(`🚀 Kicking off wishlist missing tracks process`);
    try {
        process.status = 'running';
        // Note: Wishlist processes don't affect sync page refresh button state
        document.getElementById(`begin-analysis-btn-${playlistId}`).style.display = 'none';
        document.getElementById(`cancel-all-btn-${playlistId}`).style.display = 'inline-block';

        // Check if force download toggle is enabled
        const forceDownloadCheckbox = document.getElementById(`force-download-all-${playlistId}`);
        const forceDownloadAll = forceDownloadCheckbox ? forceDownloadCheckbox.checked : false;

        // Hide the force download toggle during processing
        const forceToggleContainer = forceDownloadCheckbox ? forceDownloadCheckbox.closest('.force-download-toggle-container') : null;
        if (forceToggleContainer) {
            forceToggleContainer.style.display = 'none';
        }

        // Extract track IDs from what the user is currently seeing in the modal
        // This prevents race conditions where wishlist changes between modal open and analysis start
        const trackIds = process.tracks ? process.tracks.map(t => t.spotify_track_id || t.id).filter(id => id) : null;
        console.log(`🎯 [Wishlist] Sending ${trackIds ? trackIds.length : 'all'} specific track IDs to prevent race condition`);

        const response = await fetch('/api/wishlist/download_missing', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                force_download_all: forceDownloadAll,
                category: window.currentWishlistCategory,  // Keep for backward compat
                track_ids: trackIds,  // NEW: Send exact tracks to process
                // "Whole album via Lidarr"; undefined (toggle hidden) = server default
                lidarr_whole_album: (typeof getDownloadModalLidarrWholeAlbum === 'function')
                    ? getDownloadModalLidarrWholeAlbum(playlistId)
                    : undefined,
            })
        });

        const data = await response.json();
        if (!data.success) {
            // Special handling for auto-processing conflict
            if (response.status === 409) {
                console.log('🤖 [Wishlist] Auto-processing is running, redirecting to download manager');
                showToast('Wishlist auto-processing is already running. Opening Download Manager...', 'info');

                // Close wishlist modal and show download manager
                const wishlistModal = document.getElementById('download-modal-wishlist');
                if (wishlistModal) {
                    wishlistModal.remove();
                }
                delete activeDownloadProcesses[playlistId];

                // Open download manager to show active batch
                setTimeout(() => {
                    const downloadManager = document.getElementById('download-manager-modal');
                    if (downloadManager) {
                        downloadManager.style.display = 'flex';
                    } else {
                        openDownloadManagerModal();
                    }
                }, 300);
                return;
            }
            // Special handling for rate limit
            if (response.status === 429) {
                throw new Error(`${data.error} Try closing some other download processes first.`);
            }
            throw new Error(data.error);
        }

        process.batchId = data.batch_id;
        console.log(`✅ Wishlist process started successfully. Batch ID: ${data.batch_id}`);

        // Start polling for updates
        startModalDownloadPolling(playlistId);

    } catch (error) {
        console.error('Error starting wishlist missing tracks process:', error);
        showToast(`Error: ${error.message}`, 'error');

        // Reset UI state on error
        process.status = 'idle';
        // Note: Wishlist processes don't affect sync page refresh button state
        document.getElementById(`begin-analysis-btn-${playlistId}`).style.display = 'inline-block';
        document.getElementById(`cancel-all-btn-${playlistId}`).style.display = 'none';

        // Show the force download toggle again
        const forceToggleContainer = document.querySelector(`#force-download-all-${playlistId}`)?.closest('.force-download-toggle-container');
        if (forceToggleContainer) {
            forceToggleContainer.style.display = 'flex';
        }
    }
}

async function startMissingTracksProcess(playlistId) {
    const process = activeDownloadProcesses[playlistId];
    if (!process) return;

    console.log(`🚀 Kicking off unified missing tracks process for playlist: ${playlistId}`);
    try {
        process.status = 'running';
        updatePlaylistCardUI(playlistId);
        updateRefreshButtonState();

        // Set album to downloading status if this is an artist album
        if (playlistId.startsWith('artist_album_')) {
            // Format: artist_album_{artist.id}_{album.id}
            const parts = playlistId.split('_');
            if (parts.length >= 4) {
                const albumId = parts.slice(3).join('_'); // In case album ID has underscores
                const totalTracks = process.tracks ? process.tracks.length : 0;
                setAlbumDownloadingStatus(albumId, 0, totalTracks);
                console.log(`🔄 Set album ${albumId} to downloading status (0/${totalTracks} tracks)`);
                console.log(`🔍 Virtual playlist ID: ${playlistId} → Album ID: ${albumId}`);
            }
        }

        // Update YouTube playlist phase to 'downloading' if this is a YouTube playlist
        if (playlistId.startsWith('youtube_')) {
            const urlHash = playlistId.replace('youtube_', '');
            updateYouTubeCardPhase(urlHash, 'downloading');
            // Also update mirrored playlist card if applicable
            if (urlHash.startsWith('mirrored_')) {
                updateMirroredCardPhase(urlHash, 'downloading');
            }
        }

        // Update Tidal playlist phase to 'downloading' if this is a Tidal playlist
        if (playlistId.startsWith('tidal_')) {
            const tidalPlaylistId = playlistId.replace('tidal_', '');
            if (tidalPlaylistStates[tidalPlaylistId]) {
                tidalPlaylistStates[tidalPlaylistId].phase = 'downloading';
                updateTidalCardPhase(tidalPlaylistId, 'downloading');
                console.log(`🔄 Updated Tidal playlist ${tidalPlaylistId} to downloading phase`);
            }
        }

        // Update Beatport chart phase to 'downloading' if this is a Beatport chart
        if (playlistId.startsWith('beatport_')) {
            const urlHash = playlistId.replace('beatport_', '');
            const state = youtubePlaylistStates[urlHash];

            if (state && state.is_beatport_playlist) {
                const chartHash = state.beatport_chart_hash || urlHash;

                // Update frontend states
                state.phase = 'downloading';
                if (beatportChartStates[chartHash]) {
                    beatportChartStates[chartHash].phase = 'downloading';
                }

                // Update card UI
                updateBeatportCardPhase(chartHash, 'downloading');

                // Update backend state
                try {
                    fetch(`/api/beatport/charts/update-phase/${chartHash}`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ phase: 'downloading' })
                    });
                } catch (error) {
                    console.warn('⚠️ Error updating backend Beatport phase to downloading:', error);
                }

                console.log(`🔄 Updated Beatport chart ${chartHash} to downloading phase`);
            }
        }

        // Update Spotify Public playlist phase to 'downloading' if this is a Spotify Public playlist
        if (playlistId.startsWith('spotify_public_')) {
            const urlHash = playlistId.replace('spotify_public_', '');
            if (spotifyPublicPlaylistStates[urlHash]) {
                spotifyPublicPlaylistStates[urlHash].phase = 'downloading';
                spotifyPublicPlaylistStates[urlHash].convertedSpotifyPlaylistId = playlistId;
                updateSpotifyPublicCardPhase(urlHash, 'downloading');

                try {
                    fetch(`/api/spotify-public/update_phase/${urlHash}`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ phase: 'downloading', converted_spotify_playlist_id: playlistId })
                    });
                } catch (error) {
                    console.warn('Error updating backend Spotify Public phase to downloading:', error);
                }

                console.log(`🔄 Updated Spotify Public playlist ${urlHash} to downloading phase`);
            }
        }

        // Update Deezer playlist phase to 'downloading' if this is a Deezer playlist
        if (playlistId.startsWith('deezer_')) {
            const deezerPlaylistId = playlistId.replace('deezer_', '');
            if (deezerPlaylistStates[deezerPlaylistId]) {
                deezerPlaylistStates[deezerPlaylistId].phase = 'downloading';
                deezerPlaylistStates[deezerPlaylistId].convertedSpotifyPlaylistId = playlistId;
                updateDeezerCardPhase(deezerPlaylistId, 'downloading');

                try {
                    fetch(`/api/deezer/update_phase/${deezerPlaylistId}`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ phase: 'downloading', converted_spotify_playlist_id: playlistId })
                    });
                } catch (error) {
                    console.warn('Error updating backend Deezer phase to downloading:', error);
                }

                console.log(`🔄 Updated Deezer playlist ${deezerPlaylistId} to downloading phase`);
            }
        }

        // Update ListenBrainz playlist phase to 'downloading' if this is a ListenBrainz playlist
        if (playlistId.startsWith('listenbrainz_')) {
            const playlistMbid = playlistId.replace('listenbrainz_', '');
            const state = listenbrainzPlaylistStates[playlistMbid];

            if (state) {
                // Update frontend state
                state.phase = 'downloading';

                // Update backend state
                try {
                    fetch(`/api/listenbrainz/update-phase/${playlistMbid}`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ phase: 'downloading' })
                    });
                } catch (error) {
                    console.warn('⚠️ Error updating backend ListenBrainz phase to downloading:', error);
                }

                console.log(`🔄 Updated ListenBrainz playlist ${playlistMbid} to downloading phase`);
            }
        }
        document.getElementById(`begin-analysis-btn-${playlistId}`).style.display = 'none';
        document.getElementById(`cancel-all-btn-${playlistId}`).style.display = 'inline-block';

        // Hide wishlist button if it exists (only for non-wishlist modals)
        const wishlistBtn = document.getElementById(`add-to-wishlist-btn-${playlistId}`);
        if (wishlistBtn) {
            wishlistBtn.style.display = 'none';
        }

        // Add to discover download sidebar if this is a discover page download
        if (process.discoverMetadata) {
            const playlistName = process.playlist.name;
            const imageUrl = process.discoverMetadata.imageUrl;
            const type = process.discoverMetadata.type;
            addDiscoverDownload(playlistId, playlistName, type, imageUrl);
            console.log(`📥 [BEGIN ANALYSIS] Added discover download: ${playlistName}`);
        }

        // Check if force download toggle is enabled
        const forceDownloadCheckbox = document.getElementById(`force-download-all-${playlistId}`);
        const forceDownloadAll = forceDownloadCheckbox ? forceDownloadCheckbox.checked : false;

        // Issue #797 — per-request "Skip AcoustID verification" toggle. Absent
        // checkbox (other call sites) → false, so behavior is unchanged there.
        const skipAcoustidCheckbox = document.getElementById(`skip-acoustid-${playlistId}`);
        const skipAcoustid = skipAcoustidCheckbox ? skipAcoustidCheckbox.checked : false;

        // Check if playlist folder mode toggle is enabled (only for sync page playlists)
        const playlistFolderMode = typeof isPlaylistOrganizeEnabled === 'function'
            ? isPlaylistOrganizeEnabled(playlistId)
            : (document.getElementById(`playlist-folder-mode-${playlistId}`)?.checked ?? false);

        // Hide the force download toggle during processing
        const forceToggleContainer = forceDownloadCheckbox ? forceDownloadCheckbox.closest('.force-download-toggle-container') : null;
        if (forceToggleContainer) {
            forceToggleContainer.style.display = 'none';
        }

        // Filter tracks based on checkbox selection (if checkboxes exist in this modal)
        const tbody = document.getElementById(`download-tracks-tbody-${playlistId}`);
        let selectedTracks = process.tracks;
        if (tbody) {
            const allCbs = tbody.querySelectorAll('.track-select-cb');
            if (allCbs.length > 0) {
                // Checkboxes exist — filter to only checked tracks
                const checkedCbs = tbody.querySelectorAll('.track-select-cb:checked');
                const selectedIndices = new Set([...checkedCbs].map(cb => parseInt(cb.dataset.trackIndex)));
                console.log(`🔲 [Track Selection] Total checkboxes: ${allCbs.length}, Checked: ${checkedCbs.length}`);
                console.log(`🔲 [Track Selection] Checked indices:`, [...selectedIndices]);
                console.log(`🔲 [Track Selection] process.tracks has ${process.tracks.length} items, first: "${process.tracks[0]?.name}", last: "${process.tracks[process.tracks.length - 1]?.name}"`);
                // Stamp each selected track with its original table index so the backend
                // maps status updates back to the correct modal row
                selectedTracks = process.tracks
                    .map((track, i) => ({ ...track, _original_index: i }))
                    .filter(track => selectedIndices.has(track._original_index));
                console.log(`🔲 [Track Selection] Filtered to ${selectedTracks.length} tracks:`, selectedTracks.map(t => `[${t._original_index}] ${t.name}`));
                // Disable checkboxes once analysis starts
                allCbs.forEach(cb => { cb.disabled = true; });
            }
        }
        const selectAllCb = document.getElementById(`select-all-${playlistId}`);
        if (selectAllCb) selectAllCb.disabled = true;

        // Prepare request body - add album/artist context for artist album downloads
        const wingItState = youtubePlaylistStates[playlistId] || {};
        const isWingIt = wingItState.wing_it || false;
        const requestBody = {
            tracks: selectedTracks,
            force_download_all: forceDownloadAll || isWingIt,
            ignore_manual_matches: forceDownloadAll,
            wing_it: isWingIt,
            skip_acoustid: skipAcoustid,
            // The Quality Profile chosen in this dialog (P1-01). null keeps the
            // server's own order: mirror assignment, then the global default —
            // i.e. exactly the pre-selector behaviour.
            quality_profile_id: getDownloadModalQualityProfileId(playlistId),
            // "Whole album via Lidarr"; undefined (toggle hidden) = server default
            lidarr_whole_album: (typeof getDownloadModalLidarrWholeAlbum === 'function')
                ? getDownloadModalLidarrWholeAlbum(playlistId)
                : undefined,
            // Provider hint so a mirror lookup can't be defeated by two providers
            // sharing an upstream playlist id (P2-01). Only sent when the ref
            // actually identifies a provider: the server treats an exact source
            // match as decisive, so a guessed 'spotify' would resolve a
            // YouTube/Beatport playlist to a Spotify mirror (R2-14).
            source: (typeof knownPlaylistSourceForRef === 'function')
                ? (knownPlaylistSourceForRef(playlistId) || undefined)
                : undefined,
        };

        // If this is an artist album download, use album name and include full context
        // Match 'artist_album_', 'enhanced_search_album_', 'discover_album_', and 'seasonal_album_' prefixes
        // Note: 'enhanced_search_track_' is excluded — single track search results use singles context
        const _isAlbumContext = isAlbumContextPlaylistId(playlistId);
        const _isSearchTrack = playlistId.startsWith('enhanced_search_track_') || playlistId.startsWith('gsearch_track_');
        if (_isAlbumContext || _isSearchTrack) {
            requestBody.playlist_name = process.album?.name || process.playlist.name;
            requestBody.is_album_download = _isAlbumContext; // false for single track search results
            requestBody.album_context = process.album;   // Full Spotify album object
            requestBody.artist_context = process.artist; // Full Spotify artist object
            console.log(`🎵 [${_isAlbumContext ? 'Album' : 'Single Track'}] Sending context: ${process.album?.name} by ${process.artist?.name}`);
        } else {
            // For playlists/wishlists, use the virtual playlist name
            requestBody.playlist_name = process.playlist.name;
            // Add playlist folder mode flag for sync page playlists
            requestBody.playlist_folder_mode = playlistFolderMode;
            if (playlistFolderMode) {
                console.log(`📁 [Playlist Folder] Enabled for playlist: ${process.playlist.name}`);
            }
        }

        let response = await fetch(`/api/playlists/${playlistId}/start-missing-process`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(requestBody)
        });

        let data = await response.json();
        // Blocklist (Phase 2b): whole album/artist is blocked → confirm override.
        if (data.blocked) {
            if (!confirmBlockedDownload(data)) {
                showToast(`Skipped — ${data.blocked_name} is blocklisted`, 'info');
                return;
            }
            requestBody.ignore_blocklist = true;
            response = await fetch(`/api/playlists/${playlistId}/start-missing-process`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(requestBody)
            });
            data = await response.json();
        }
        if (!data.success) {
            // Special handling for rate limit
            if (response.status === 429) {
                throw new Error(`${data.error} Try closing some other download processes first.`);
            }
            throw new Error(data.error);
        }

        process.batchId = data.batch_id;

        // Update Beatport backend state with download_process_id now that we have the batchId
        if (playlistId.startsWith('beatport_')) {
            const urlHash = playlistId.replace('beatport_', '');
            const state = youtubePlaylistStates[urlHash];
            if (state && state.is_beatport_playlist) {
                const chartHash = state.beatport_chart_hash || urlHash;
                try {
                    fetch(`/api/beatport/charts/update-phase/${chartHash}`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            phase: 'downloading',
                            download_process_id: data.batch_id
                        })
                    });
                    console.log(`🔄 Updated Beatport backend with download_process_id: ${data.batch_id}`);
                } catch (error) {
                    console.warn('⚠️ Error updating Beatport backend with download_process_id:', error);
                }
            }
        }

        // Update ListenBrainz backend state with download_process_id and convertedSpotifyPlaylistId
        if (playlistId.startsWith('listenbrainz_')) {
            const playlistMbid = playlistId.replace('listenbrainz_', '');
            const state = listenbrainzPlaylistStates[playlistMbid];
            if (state) {
                // Store in frontend state
                state.download_process_id = data.batch_id;
                state.convertedSpotifyPlaylistId = playlistId;

                // Update backend state
                try {
                    fetch(`/api/listenbrainz/update-phase/${playlistMbid}`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            phase: 'downloading',
                            download_process_id: data.batch_id,
                            converted_spotify_playlist_id: playlistId
                        })
                    });
                    console.log(`🔄 Updated ListenBrainz backend with download_process_id: ${data.batch_id}`);
                } catch (error) {
                    console.warn('⚠️ Error updating ListenBrainz backend with download_process_id:', error);
                }
            }
        }

        startModalDownloadPolling(playlistId);
    } catch (error) {
        showToast(`Failed to start process: ${error.message}`, 'error');
        process.status = 'cancelled';

        // Reset button states on error
        const beginBtn = document.getElementById(`begin-analysis-btn-${playlistId}`);
        const cancelBtn = document.getElementById(`cancel-all-btn-${playlistId}`);
        const wishlistBtn = document.getElementById(`add-to-wishlist-btn-${playlistId}`);
        if (beginBtn) beginBtn.style.display = 'inline-block';
        if (cancelBtn) cancelBtn.style.display = 'none';
        if (wishlistBtn) wishlistBtn.style.display = 'inline-block';

        // Show the force download toggle again
        const forceToggleContainer = document.querySelector(`#force-download-all-${playlistId}`)?.closest('.force-download-toggle-container');
        if (forceToggleContainer) {
            forceToggleContainer.style.display = 'flex';
        }

        cleanupDownloadProcess(playlistId);
    }
}


function isAlbumContextPlaylistId(playlistId) {
    return ['artist_album_', 'enhanced_search_album_', 'discover_album_', 'seasonal_album_',
        'spotify_library_', 'issue_download_', 'library_redownload_', 'beatport_release_']
        .some(prefix => playlistId.startsWith(prefix));
}

// the library half of Begin Analysis, read-only, so the modal opens knowing
// what's owned instead of a column of 'pending'. nothing is queued. a long
// playlist or wishlist is asked in blocks: no request holds a server thread
// for the whole list, and the rows fill in as each block answers.
async function previewModalOwnership(playlistId) {
    const BLOCK = 200;
    const process = activeDownloadProcesses[playlistId];
    if (!process || !process.tracks?.length) return;
    const isAlbum = isAlbumContextPlaylistId(playlistId);
    const progressText = document.getElementById(`analysis-progress-text-${playlistId}`);
    if (progressText) progressText.textContent = 'Checking your library...';
    const results = [];
    for (let start = 0; start < process.tracks.length; start += BLOCK) {
        let data = null;
        try {
            const response = await fetch(`/api/playlists/${playlistId}/ownership-preview`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    // each row keeps its place in the whole list
                    tracks: process.tracks.slice(start, start + BLOCK)
                        .map((track, offset) => ({ ...track, _original_index: start + offset })),
                    is_album_download: isAlbum,
                    album_context: isAlbum ? process.album : null,
                    artist_context: isAlbum ? process.artist : null,
                }),
            });
            data = await response.json();
        } catch (error) {
            console.debug('ownership preview failed:', error);
        }
        // begin analysis ran (or the modal closed) while we waited: its answer wins
        if (activeDownloadProcesses[playlistId] !== process || process.status !== 'idle') return;
        if (!data?.success || !Array.isArray(data.results)) {
            if (progressText) progressText.textContent = 'Ready to start';
            return;
        }
        updateTrackAnalysisResults(playlistId, data.results);
        results.push(...data.results);
    }
    // Add to Wishlist reads this so it doesn't queue songs you own (#1910)
    process.ownedIndices = new Set(results.filter(r => r.found).map(r => r.track_index));
    const found = results.filter(r => r.found).length;
    const missing = results.length - found;
    const foundEl = document.getElementById(`stat-found-${playlistId}`);
    const missingEl = document.getElementById(`stat-missing-${playlistId}`);
    if (foundEl) foundEl.textContent = found;
    if (missingEl) missingEl.textContent = missing;
    if (progressText) {
        progressText.textContent = missing
            ? `${found} in your library, ${missing} missing`
            : 'All in your library';
    }
}

function updateTrackAnalysisResults(playlistId, results) {
    // Update match results for all rows (tracks are now pre-populated)
    for (const result of results) {
        const matchElement = document.getElementById(`match-${playlistId}-${result.track_index}`);
        if (matchElement) {
            // the preview marks a missing track the user already wants
            if (!result.found && result.in_wishlist && window.markWishlistedTrack) {
                window.markWishlistedTrack(matchElement);
                continue;
            }
            matchElement.textContent = result.found ? '✅ Found' : '❌ Missing';
            matchElement.className = `track-match-status ${result.found ? 'match-found' : 'match-missing'}`;
        }
    }
}

function getModalTrackArtistName(track, fallbackArtist = '') {
    const formatted = formatArtists(track?.artists);
    if (formatted && formatted !== 'Unknown Artist') return formatted;
    return track?.artist_name || track?.artist || fallbackArtist || formatted || '';
}

function getModalTrackAlbumTitle(track, process = null) {
    if (track?.album) {
        if (typeof track.album === 'string') return track.album;
        if (track.album.name) return track.album.name;
        if (track.album.title) return track.album.title;
    }
    if (process?.album) {
        return process.album.name || process.album.title || '';
    }
    return '';
}

// Shared analysis/progress body. Each opener retains its own hero, footer and job lifecycle.
function renderDownloadModalBody(playlistId, tracks, labels = ['Track', 'Artist', 'Library Match']) {
    return `
            <div class="download-missing-modal-body">
                <div class="download-progress-section">
                    <div class="progress-item">
                        <div class="progress-label">
                            🔍 Library Analysis
                            <span id="analysis-progress-text-${playlistId}">Ready to start</span>
                        </div>
                        <div class="progress-bar">
                            <div class="progress-fill analysis" id="analysis-progress-fill-${playlistId}"></div>
                        </div>
                    </div>
                    <div class="progress-item">
                        <div class="progress-label">
                            ⏬ Downloads
                            <span id="download-progress-text-${playlistId}">Waiting for analysis</span>
                        </div>
                        <div class="progress-bar">
                            <div class="progress-fill download" id="download-progress-fill-${playlistId}"></div>
                        </div>
                    </div>
                </div>
                <div class="download-tracks-section">
                    <div class="download-tracks-header">
                        <h3 class="download-tracks-title">📋 Track Analysis & Download Status</h3>
                        <span class="track-selection-count" id="track-selection-count-${playlistId}">${tracks.length} / ${tracks.length} tracks selected</span>
                    </div>
                    <div class="download-tracks-table-container">
                        <table class="download-tracks-table">
                            <!-- fixed layout sizes columns from here: the name takes the room, the rest stay put -->
                            <colgroup>
                                <col class="dmt-col-select"><col class="dmt-col-num"><col><col class="dmt-col-artist">
                                <col class="dmt-col-duration"><col class="dmt-col-status"><col class="dmt-col-status"><col class="dmt-col-actions">
                            </colgroup>
                            <thead>
                                <tr>
                                    <th class="track-select-header">
                                        <input type="checkbox" class="track-select-all"
                                               id="select-all-${playlistId}" checked
                                               onchange="toggleAllTrackSelections('${playlistId}', this.checked)">
                                    </th>
                                    <th>#</th>
                                    <th>${escapeHtml(labels[0])}</th>
                                    <th>${escapeHtml(labels[1])}</th>
                                    <th>Duration</th>
                                    <th>${escapeHtml(labels[2])}</th>
                                    <th>Download Status</th>
                                    <th>Actions</th>
                                </tr>
                            </thead>
                            <tbody id="download-tracks-tbody-${playlistId}">
                                ${tracks.map((track, index) => `
                                    <tr data-track-index="${index}">
                                        <td class="track-select-cell">
                                            <input type="checkbox" class="track-select-cb"
                                                   data-track-index="${index}" checked
                                                   onchange="updateTrackSelectionCount('${playlistId}')">
                                        </td>
                                        <td class="track-number">${index + 1}</td>
                                        <td class="track-name" title="${escapeHtml(track.name)}">${renderModalTrackPlayButton(playlistId, index)}${renderModalTrackPlaylistButton(playlistId, index)}<span class="track-name-text">${escapeHtml(track.name)}</span></td>
                                        <td class="track-artist" title="${escapeHtml(formatArtists(track.artists))}">${escapeHtml(formatArtists(track.artists))}</td>
                                        <td class="track-duration">${formatDuration(track.duration_ms)}</td>
                                        <td class="track-match-status match-checking" id="match-${playlistId}-${index}">🔍 Pending</td>
                                        <td class="track-download-status" id="download-${playlistId}-${index}">-</td>
                                        <td class="track-actions" id="actions-${playlistId}-${index}">-</td>
                                    </tr>
                                `).join('')}
                            </tbody>
                        </table>
                    </div>
                </div>
            </div>
    `;
}

function renderModalTrackPlayButton(playlistId, trackIndex) {
    return `<button class="modal-track-play-btn" onclick="event.stopPropagation(); playDownloadModalTrack('${escapeForInlineJs(playlistId)}', ${trackIndex})" title="Play track">&#9654;</button>`;
}

// the add-to-playlist picker lives in the react bundle (features/playlists),
// so this only hands it the row's artist + title
function renderModalTrackPlaylistButton(playlistId, trackIndex) {
    return `<button class="modal-track-play-btn modal-track-add-btn" onclick="event.stopPropagation(); addDownloadModalTrackToPlaylist('${escapeForInlineJs(playlistId)}', ${trackIndex}, this)" title="Add to playlist" aria-label="Add to playlist"><svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true"><path fill="currentColor" d="M14 10H3v2h11v-2zm0-4H3v2h11V6zm4 8v-4h-2v4h-4v2h4v4h2v-4h4v-2h-4zM3 16h7v-2H3v2z"/></svg></button>`;
}

function addDownloadModalTrackToPlaylist(playlistId, trackIndex, button) {
    const process = activeDownloadProcesses[playlistId];
    const track = process?.tracks?.[trackIndex] || playlistTrackCache[playlistId]?.[trackIndex];
    if (!track) {
        showToast('Track is no longer available in this modal', 'error');
        return;
    }
    if (typeof window.openAddToPlaylist !== 'function') {
        showToast('Playlists are still loading, try again in a moment', 'error');
        return;
    }
    // the main artist, not the joined credit: identify matches on it
    const artists = Array.isArray(track.artists) ? track.artists : [];
    const first = artists[0];
    let artistName = (typeof first === 'string' ? first : first?.name)
        || getModalTrackArtistName(track, process?.artist?.name || '');
    if (artistName === 'Unknown Artist') artistName = '';
    window.openAddToPlaylist({
        track_name: track.name || track.title || '',
        artist_name: artistName || '',
        album_name: getModalTrackAlbumTitle(track, process) || '',
        duration_ms: Number(track.duration_ms) || 0,
    }, button);
}

async function playTrackFromLibraryOrStream(track, albumTitle = '', artistName = '') {
    const title = track?.title || track?.name || '';
    if (!title) {
        showToast('No track title available to play', 'error');
        return;
    }

    if (track?.file_path && typeof playLibraryTrack === 'function') {
        await playLibraryTrack({
            id: track.id || track.track_id || null,
            title,
            file_path: track.file_path,
            _stats_image: track._stats_image || track.album_thumb_url || null,
            bitrate: track.bitrate,
            artist_id: track.artist_id,
            album_id: track.album_id
        }, albumTitle, artistName);
        return;
    }

    try {
        const res = await fetch('/api/stats/resolve-track', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ title, artist: artistName })
        });
        const data = await res.json();
        if (data.success && data.track && data.track.file_path && typeof playLibraryTrack === 'function') {
            await playLibraryTrack({
                ...data.track,
                title: data.track.title || title,
                _stats_image: data.track.album_thumb_url || data.track.artist_thumb_url || null
            }, data.track.album_title || albumTitle, data.track.artist_name || artistName);
            return;
        }
    } catch (e) {
        console.debug('Library resolve failed before stream fallback:', e);
    }

    if (typeof _gsPlayTrack === 'function') {
        await _gsPlayTrack(title, artistName, albumTitle);
    } else {
        showToast('Playback is not available here', 'error');
    }
}

async function playDownloadModalTrack(playlistId, trackIndex) {
    const process = activeDownloadProcesses[playlistId];
    const track = process?.tracks?.[trackIndex] || playlistTrackCache[playlistId]?.[trackIndex];
    if (!track) {
        showToast('Track is no longer available in this modal', 'error');
        return;
    }

    await playTrackFromLibraryOrStream(
        track,
        getModalTrackAlbumTitle(track, process),
        getModalTrackArtistName(track, process?.artist?.name || '')
    );
}



// ============================================================================
// GLOBAL BATCHED POLLING SYSTEM - Optimized for multiple concurrent modals
// ============================================================================

let globalDownloadStatusPoller = null;
let globalPollingFailureCount = 0; // Track consecutive failures for exponential backoff
let globalPollingBaseInterval = 2000; // Base polling interval in ms - MATCHES sync.py exactly

// open modals ride along as watching=, so the server keeps a finished batch
// alive while someone is still picking candidates for its not-found rows.
function _modalIsOpen(modal) {
    return !!(modal && modal.isConnected && modal.style.display !== 'none');
}

function _batchStatusQuery(batchIds, batchToPlaylistMap) {
    const parts = batchIds.map(id => `batch_ids=${encodeURIComponent(id)}`);
    batchIds.forEach((id) => {
        if (_modalIsOpen(activeDownloadProcesses[batchToPlaylistMap[id]]?.modalElement)) {
            parts.push(`watching=${encodeURIComponent(id)}`);
        }
    });
    return parts.join('&');
}

// a backgrounded tab skips the status poll, so its open modals send a small
// keepalive instead. once a minute is well inside the server's 5 minute grace,
// and browsers throttle hidden-tab timers to about that anyway.
const _HIDDEN_KEEPALIVE_MS = 60000;
let _lastHiddenKeepalive = 0;

function _keepWatchedBatchesAlive(now = Date.now()) {
    if (now - _lastHiddenKeepalive < _HIDDEN_KEEPALIVE_MS) return;
    const batchIds = Object.values(activeDownloadProcesses)
        .filter(p => p.batchId && !p.batchGone && _modalIsOpen(p.modalElement))
        .map(p => p.batchId);
    if (batchIds.length === 0) return;
    _lastHiddenKeepalive = now;
    fetch('/api/download_status/watch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ batch_ids: batchIds }),
    }).catch(() => {});
}

function startGlobalDownloadPolling() {
    // Always run HTTP polling as a fallback — WebSocket connections can silently
    // stop delivering messages (room subscription lost, server emit error, proxy
    // timeout) without triggering a disconnect event. The 2-second poll is cheap
    // (single batched request) and ensures modals never go stale.
    if (globalDownloadStatusPoller) {
        console.debug('🔄 [Global Polling] Already running, skipping start');
        return; // Prevent duplicate pollers
    }

    console.log('🔄 [Global Polling] Starting batched download status polling');

    globalDownloadStatusPoller = setInterval(async () => {
        if (document.hidden) { _keepWatchedBatchesAlive(); return; } // no full poll while hidden
        // Get all active processes that need polling
        const activeBatchIds = [];
        const batchToPlaylistMap = {};
        let hasOpenWishlistModal = false;

        Object.entries(activeDownloadProcesses).forEach(([playlistId, process]) => {
            // Include running AND recently-completed batches — ensures late task
            // status updates still reach the modal so rows don't freeze mid-download
            if (process.batchId && !process.batchGone && (process.status === 'running' || process.status === 'complete')) {
                activeBatchIds.push(process.batchId);
                batchToPlaylistMap[process.batchId] = playlistId;
            }

            // Check if there's an open wishlist modal (visible and idle/waiting)
            if (playlistId === 'wishlist' && process.modalElement &&
                process.modalElement.style.display === 'flex' &&
                (!process.batchId || process.status !== 'running')) {
                hasOpenWishlistModal = true;
            }
        });

        // Special handling for open wishlist modal - check for new auto-processing
        if (hasOpenWishlistModal) {
            try {
                const response = await fetch('/api/active-processes');
                if (response.ok) {
                    const data = await response.json();
                    const processes = data.active_processes || [];
                    const serverWishlistProcess = processes.find(p => p.playlist_id === 'wishlist');

                    if (serverWishlistProcess) {
                        console.log('🔄 [Global Polling] Detected auto-processing for open wishlist modal - rehydrating');
                        await rehydrateModal(serverWishlistProcess, false); // false = not user-requested
                    }
                }
            } catch (error) {
                console.debug('⚠️ [Global Polling] Failed to check for wishlist auto-processing:', error);
            }
        }

        if (activeBatchIds.length === 0) {
            console.debug('📊 [Global Polling] No active processes, continuing polling');
            return;
        }

        try {
            // Single batched API call for all active processes
            const queryParams = _batchStatusQuery(activeBatchIds, batchToPlaylistMap);
            const response = await fetch(`/api/download_status/batch?${queryParams}`);

            if (!response.ok) {
                throw new Error(`HTTP ${response.status}: ${response.statusText}`);
            }

            const data = await response.json();
            console.debug(`📊 [Global Polling] Received batched update for ${Object.keys(data.batches).length} processes`);

            // Process each batch's status data using existing logic
            // a batch the server dropped is over: end it here too (#1384)
            _vanishedBatchIds(activeBatchIds, data.batches, _batchMissCounts)
                .forEach((batchId) => _endVanishedProcess(batchToPlaylistMap[batchId]));

            Object.entries(data.batches).forEach(([batchId, statusData]) => {
                const playlistId = batchToPlaylistMap[batchId];
                if (!playlistId || statusData.error) {
                    if (statusData.error) {
                        console.error(`❌ [Global Polling] Error for batch ${batchId}:`, statusData.error);
                    }
                    return;
                }

                // Use existing modal update logic - zero changes needed!
                processModalStatusUpdate(playlistId, statusData);
            });

            // ENHANCED: Reset failure count on successful polling
            globalPollingFailureCount = 0;

        } catch (error) {
            console.error('❌ [Global Polling] Batched request failed:', error);

            // ENHANCED: Implement exponential backoff on failure
            globalPollingFailureCount++;

            if (globalPollingFailureCount >= 5) {
                console.error(`🚨 [Global Polling] ${globalPollingFailureCount} consecutive failures, continuing with backoff`);
                // Don't stop polling - just continue with exponential backoff
            }

            // Exponential backoff: increase interval temporarily
            const backoffInterval = Math.min(globalPollingBaseInterval * Math.pow(2, globalPollingFailureCount - 1), 8000);
            console.warn(`⚠️ [Global Polling] Failure ${globalPollingFailureCount}/5, backing off to ${backoffInterval}ms`);

            // Temporarily adjust the polling interval
            if (globalDownloadStatusPoller) {
                clearInterval(globalDownloadStatusPoller);
                globalDownloadStatusPoller = null;

                // Restart with backoff interval
                setTimeout(() => {
                    if (Object.keys(activeDownloadProcesses).length > 0) {
                        startGlobalDownloadPollingWithInterval(backoffInterval);
                    }
                }, backoffInterval);
            }
        }
    }, globalPollingBaseInterval); // Use base interval initially
}

function startGlobalDownloadPollingWithInterval(interval) {
    if (globalDownloadStatusPoller) {
        console.debug('🔄 [Global Polling] Already running, skipping start with interval');
        return;
    }

    console.log(`🔄 [Global Polling] Starting with interval ${interval}ms`);

    // Use the exact same logic as startGlobalDownloadPolling but with custom interval
    globalDownloadStatusPoller = setInterval(async () => {
        const activeBatchIds = [];
        const batchToPlaylistMap = {};
        let hasOpenWishlistModal = false;

        Object.entries(activeDownloadProcesses).forEach(([playlistId, process]) => {
            if (process.batchId && !process.batchGone && (process.status === 'running' || process.status === 'complete')) {
                activeBatchIds.push(process.batchId);
                batchToPlaylistMap[process.batchId] = playlistId;
            }

            // Check if there's an open wishlist modal (visible and idle/waiting)
            if (playlistId === 'wishlist' && process.modalElement &&
                process.modalElement.style.display === 'flex' &&
                (!process.batchId || process.status !== 'running')) {
                hasOpenWishlistModal = true;
            }
        });

        // Special handling for open wishlist modal - check for new auto-processing
        if (hasOpenWishlistModal) {
            try {
                const response = await fetch('/api/active-processes');
                if (response.ok) {
                    const data = await response.json();
                    const processes = data.active_processes || [];
                    const serverWishlistProcess = processes.find(p => p.playlist_id === 'wishlist');

                    if (serverWishlistProcess) {
                        console.log('🔄 [Global Polling] Detected auto-processing for open wishlist modal - rehydrating');
                        await rehydrateModal(serverWishlistProcess, false); // false = not user-requested
                    }
                }
            } catch (error) {
                console.debug('⚠️ [Global Polling] Failed to check for wishlist auto-processing:', error);
            }
        }

        if (activeBatchIds.length === 0) {
            console.debug('📊 [Global Polling] No active processes, continuing polling');
            return;
        }

        try {
            const queryParams = _batchStatusQuery(activeBatchIds, batchToPlaylistMap);
            const response = await fetch(`/api/download_status/batch?${queryParams}`);

            if (!response.ok) {
                throw new Error(`HTTP ${response.status}: ${response.statusText}`);
            }

            const data = await response.json();
            console.debug(`📊 [Global Polling] Received batched update for ${Object.keys(data.batches).length} processes`);

            // a batch the server dropped is over: end it here too (#1384)
            _vanishedBatchIds(activeBatchIds, data.batches, _batchMissCounts)
                .forEach((batchId) => _endVanishedProcess(batchToPlaylistMap[batchId]));

            Object.entries(data.batches).forEach(([batchId, statusData]) => {
                const playlistId = batchToPlaylistMap[batchId];
                if (!playlistId || statusData.error) {
                    if (statusData.error) {
                        console.error(`❌ [Global Polling] Error for batch ${batchId}:`, statusData.error);
                    }
                    return;
                }
                processModalStatusUpdate(playlistId, statusData);
            });

            // Success - reset to normal interval if we were backing off
            globalPollingFailureCount = 0;
            if (interval !== globalPollingBaseInterval) {
                console.log('✅ [Global Polling] Recovered from backoff, returning to normal interval');
                clearInterval(globalDownloadStatusPoller);
                globalDownloadStatusPoller = null;
                startGlobalDownloadPolling(); // Restart with normal interval
            }

        } catch (error) {
            console.error('❌ [Global Polling] Request failed:', error);
            globalPollingFailureCount++;

            if (globalPollingFailureCount >= 5) {
                console.error(`🚨 [Global Polling] Too many failures, continuing with backoff`);
                // Don't stop polling - just continue with exponential backoff
            }
        }
    }, interval);
}

function stopGlobalDownloadPolling() {
    if (globalDownloadStatusPoller) {
        console.log('🛑 [Global Polling] Stopping batched download status polling');
        clearInterval(globalDownloadStatusPoller);
        globalDownloadStatusPoller = null;
    }
}

// --- Error tooltip for failed/cancelled downloads (fixed-position, escapes overflow) ---
function _getErrorTooltipPopup() {
    let el = document.getElementById('error-tooltip-popup');
    if (!el) {
        el = document.createElement('div');
        el.id = 'error-tooltip-popup';
        document.body.appendChild(el);
    }
    return el;
}

function _hideErrorTooltip() {
    const popup = document.getElementById('error-tooltip-popup');
    if (popup) popup.classList.remove('visible');
}

function _ensureErrorTooltipListeners(statusEl) {
    if (statusEl._errorTooltipBound) return;
    statusEl._errorTooltipBound = true;
    statusEl.addEventListener('mouseenter', function () {
        const msg = this.dataset.errorMsg;
        if (!msg || !this.offsetParent) return; // skip if element is hidden
        const popup = _getErrorTooltipPopup();
        popup.textContent = msg;
        popup.classList.add('visible');
        const rect = this.getBoundingClientRect();
        const popupRect = popup.getBoundingClientRect();
        let left = rect.left + rect.width / 2 - popupRect.width / 2;
        let top = rect.top - popupRect.height - 10;
        // Keep within viewport
        if (left < 8) left = 8;
        if (left + popupRect.width > window.innerWidth - 8) left = window.innerWidth - 8 - popupRect.width;
        if (top < 8) { top = rect.bottom + 10; } // flip below if no room above
        popup.style.left = left + 'px';
        popup.style.top = top + 'px';
    });
    statusEl.addEventListener('mouseleave', _hideErrorTooltip);

    // Dismiss tooltip when the scrollable modal body scrolls
    const scrollParent = statusEl.closest('.download-missing-modal-body');
    if (scrollParent && !scrollParent._errorTooltipScrollBound) {
        scrollParent._errorTooltipScrollBound = true;
        scrollParent.addEventListener('scroll', _hideErrorTooltip, { passive: true });
    }
}

function _ensureCandidatesClickListener(statusEl) {
    if (statusEl._candidatesClickBound) return;
    statusEl._candidatesClickBound = true;
    statusEl.addEventListener('click', function (e) {
        e.stopPropagation();
        _hideErrorTooltip();
        const taskId = this.dataset.taskId;
        if (!taskId) return;
        // Decide at click-time from dataset set each render: in-flight rows
        // open the live pop-in (#1156); completed and quarantined rows open
        // the rich track-detail modal (it carries the play/listen +
        // Accept/Search actions); plain failed/not-found go straight to the
        // search modal.
        if (this.dataset.liveOpen) {
            _toggleLivePopover(taskId, this);
            return;
        }
        // Cell clicks stopPropagation, so the outside-click closer never sees
        // them — close any open pop-in before opening something else.
        _hideLivePopover();
        if (this.dataset.detailOpen && typeof openTrackDetail === 'function') {
            openTrackDetail(taskId);
        } else {
            showCandidatesModal(taskId);
        }
    });
}

// --- Live status pop-in (#1156): click an in-flight status cell to watch ---
// Renders from the SAME 2s batch frames processModalStatusUpdate already
// receives (socket + poll), so there is no extra transport: each render
// stashes the task frame on the cell, the pop-in re-renders on every frame
// while open, and closes itself the moment the task leaves the in-flight
// states — wishx's "if it's no longer searching it just closes".
const _LIVE_POPOVER_STATUSES = ['pending', 'searching', 'downloading', 'queued', 'post_processing'];
let _livePopoverTaskId = null;

function _getLivePopover() {
    let el = document.getElementById('live-status-popover');
    if (!el) {
        el = document.createElement('div');
        el.id = 'live-status-popover';
        document.body.appendChild(el);
        // Outside click closes; clicks inside the pop-in don't.
        document.addEventListener('click', (e) => {
            if ((_livePopoverTaskId || _livePopoverBundleId) && !el.contains(e.target)) _hideLivePopover();
        });
    }
    return el;
}

function _hideLivePopover() {
    _livePopoverTaskId = null;
    _livePopoverBundleId = null;
    const el = document.getElementById('live-status-popover');
    if (el) el.classList.remove('visible');
}

function _fmtLiveBytes(n) {
    const v = Number(n);
    if (!Number.isFinite(v) || v <= 0) return '';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let size = v, unit = 0;
    while (size >= 1024 && unit < units.length - 1) { size /= 1024; unit += 1; }
    return `${size.toFixed(size >= 10 || unit === 0 ? 0 : 1)} ${units[unit]}`;
}

function _liveDetailLines(task) {
    // Keep in step with liveDetailLines in the React downloads page
    // (webui/src/routes/active-downloads/-adl.helpers.ts) — same payload,
    // same narration.
    const d = task.live_detail || {};
    const lines = [];
    if (d.source && !d.username) lines.push(['Searching', d.source]);
    if (d.query) {
        const ladder = d.query_count ? ` (${(d.query_index || 0) + 1}/${d.query_count})` : '';
        lines.push(['Query', `"${d.query}"${ladder}`]);
    }
    if (d.results != null) {
        const peers = d.responses ? ` from ${d.responses} peer${d.responses === 1 ? '' : 's'}` : '';
        lines.push(['Found', `${d.results} result${d.results === 1 ? '' : 's'}${peers}`]);
    }
    if (d.by_source && Object.keys(d.by_source).length) {
        lines.push(['By source', Object.entries(d.by_source)
            .sort((a, b) => b[1] - a[1]).map(([s, n]) => `${s} ${n}`).join(' · ')]);
    }
    if (d.username) {
        lines.push(['Source', d.source === 'Soulseek' ? `Soulseek · peer ${d.username}` : (d.source || d.username)]);
    }
    if (d.filename) lines.push(['File', d.filename]);
    if (d.candidate_count) lines.push(['Candidate', `${(d.candidate_index || 0) + 1} of ${d.candidate_count}`]);
    if (d.picked) {
        const bits = [];
        if (d.picked.quality) bits.push(String(d.picked.quality).toUpperCase());
        if (d.picked.bitrate) bits.push(`${d.picked.bitrate} kbps`);
        if (d.picked.size) bits.push(_fmtLiveBytes(d.picked.size));
        if (d.picked.confidence != null) bits.push(`confidence ${d.picked.confidence}`);
        if (bits.length) lines.push(['Picked', bits.join(' · ')]);
    }
    if (d.picked && (d.picked.queue_length != null || d.picked.free_upload_slots != null)) {
        // why a 'Queued, Remotely' is what it is: the peer's own queue and slots
        const bits = [];
        if (d.picked.free_upload_slots != null) bits.push(`${d.picked.free_upload_slots} free slots`);
        if (d.picked.queue_length != null) bits.push(`queue ${d.picked.queue_length}`);
        const avg = _fmtLiveBytes(d.picked.upload_speed);
        if (avg) bits.push(`${avg}/s avg`);
        if (bits.length) lines.push(['Peer stats', bits.join(' · ')]);
    }
    if (d.slskd_state) lines.push(['Queue state', d.slskd_state]);
    if (d.queued_seconds != null) lines.push(['Waited', `${d.queued_seconds}s in the remote queue`]);
    const speed = _fmtLiveBytes(d.speed);
    if (speed) lines.push(['Speed', `${speed}/s`]);
    if (d.size) {
        const done = d.bytes ? `${_fmtLiveBytes(d.bytes)} / ` : '';
        lines.push(['Size', `${done}${_fmtLiveBytes(d.size)}`]);
    }
    if (d.tried_sources) lines.push(['Tried', `${d.tried_sources} peer/file pairs so far`]);
    if (d.exhausted_sources && d.exhausted_sources.length) lines.push(['Exhausted', d.exhausted_sources.join(' · ')]);
    if (task.retry_info) lines.push(['Retry', String(task.retry_info)]);
    return lines;
}

function _renderLivePopover(task) {
    const el = _getLivePopover();
    el.textContent = '';
    const lines = _liveDetailLines(task);
    if (!lines.length) {
        el.textContent = "Waiting for the engine's next update…";
        return;
    }
    for (const [label, value] of lines) {
        const row = document.createElement('div');
        const tag = document.createElement('span');
        tag.className = 'live-popover-label';
        tag.textContent = `${label}: `;
        row.appendChild(tag);
        row.appendChild(document.createTextNode(String(value)));
        el.appendChild(row);
    }
}

function _positionLivePopover(anchor) {
    const el = _getLivePopover();
    el.classList.add('visible');
    const rect = anchor.getBoundingClientRect();
    const popupRect = el.getBoundingClientRect();
    let left = rect.left + rect.width / 2 - popupRect.width / 2;
    let top = rect.bottom + 8;
    if (left < 8) left = 8;
    if (left + popupRect.width > window.innerWidth - 8) left = window.innerWidth - 8 - popupRect.width;
    if (top + popupRect.height > window.innerHeight - 8) top = rect.top - popupRect.height - 8;
    el.style.left = left + 'px';
    el.style.top = top + 'px';
}

function _toggleLivePopover(taskId, statusEl) {
    if (_livePopoverTaskId === taskId) { _hideLivePopover(); return; }
    _hideLivePopover();
    _livePopoverTaskId = taskId;
    _renderLivePopover(statusEl._liveTask || {});
    _positionLivePopover(statusEl);
    // Dismiss when the scrollable modal body scrolls (anchor moves away).
    const scrollParent = statusEl.closest('.download-missing-modal-body');
    if (scrollParent && !scrollParent._livePopoverScrollBound) {
        scrollParent._livePopoverScrollBound = true;
        scrollParent.addEventListener('scroll', _hideLivePopover, { passive: true });
    }
}

function _refreshLivePopoverFromFrame(task) {
    if (!_livePopoverTaskId || task.task_id !== _livePopoverTaskId) return;
    if (_LIVE_POPOVER_STATUSES.includes(task.status)) {
        _renderLivePopover(task);
    } else {
        _hideLivePopover();
    }
}

// The album-bundle variant (#1156): during phase 'album_downloading' there are
// no per-track tasks — the release downloads as one unit. The waiting cells
// (and the progress line) open the same pop-in, rendered from the batch's
// album_bundle frame instead of a task frame.
let _livePopoverBundleId = null;
const _lastBundleFrames = {};

function _bundleDetailLines(bundle) {
    const b = bundle || {};
    const lines = [];
    if (b.source) lines.push(['Source', _downloadModalSourceLabel(b.source)]);
    if (b.state) lines.push(['Stage', _downloadModalBundleStateLabel(b.state)]);
    if (b.query) lines.push(['Query', `"${b.query}"`]);
    if (b.count != null && String(b.state || '').toLowerCase() === 'selecting') {
        lines.push(['Releases', String(b.count)]);
    }
    if (b.release) lines.push(['Release', b.release]);
    if (b.seeders != null) lines.push(['Seeders', String(b.seeders)]);
    if (b.grabs != null) lines.push(['Grabs', String(b.grabs)]);
    const speed = _fmtLiveBytes(b.speed);
    if (speed) lines.push(['Speed', `${speed}/s`]);
    if (b.size) {
        const done = b.downloaded ? `${_fmtLiveBytes(b.downloaded)} / ` : '';
        lines.push(['Size', `${done}${_fmtLiveBytes(b.size)}`]);
    }
    if (b.progress_percent != null || b.progress != null) {
        lines.push(['Progress', `${_downloadModalBundleProgressPercent(b)}%`]);
    }
    return lines;
}

function _renderBundlePopover(bundle) {
    const el = _getLivePopover();
    el.textContent = '';
    const lines = _bundleDetailLines(bundle);
    if (!lines.length) {
        el.textContent = "Waiting for the release downloader's next update…";
        return;
    }
    for (const [label, value] of lines) {
        const row = document.createElement('div');
        const tag = document.createElement('span');
        tag.className = 'live-popover-label';
        tag.textContent = `${label}: `;
        row.appendChild(tag);
        row.appendChild(document.createTextNode(String(value)));
        el.appendChild(row);
    }
}

function _toggleBundlePopover(playlistId, anchor) {
    if (_livePopoverBundleId === playlistId) { _hideLivePopover(); return; }
    _hideLivePopover();
    _livePopoverBundleId = playlistId;
    _renderBundlePopover(_lastBundleFrames[playlistId]);
    _positionLivePopover(anchor);
    const scrollParent = anchor.closest('.download-missing-modal-body');
    if (scrollParent && !scrollParent._livePopoverScrollBound) {
        scrollParent._livePopoverScrollBound = true;
        scrollParent.addEventListener('scroll', _hideLivePopover, { passive: true });
    }
}

function _refreshBundlePopoverFromFrame(playlistId, bundle) {
    _lastBundleFrames[playlistId] = bundle;
    if (_livePopoverBundleId === playlistId) _renderBundlePopover(bundle);
}

function _ensureBundleClickListener(el, playlistId) {
    if (el._bundleClickBound) return;
    el._bundleClickBound = true;
    el.addEventListener('click', function (e) {
        e.stopPropagation();
        _hideErrorTooltip();
        _toggleBundlePopover(playlistId, this);
    });
}

async function showCandidatesModal(taskId) {
    try {
        const resp = await fetch(`/api/downloads/task/${encodeURIComponent(taskId)}/candidates`);
        if (!resp.ok) { console.error('Failed to fetch candidates:', resp.status); return; }
        const data = await resp.json();
        _renderCandidatesModal(data);
    } catch (err) {
        console.error('Error fetching candidates:', err);
    }
}

// Format helpers used by both auto-candidates and manual-search rendering.
function _candidatesFmtSize(bytes) {
    if (!bytes) return '-';
    const units = ['B', 'KB', 'MB', 'GB'];
    let s = bytes, u = 0;
    while (s >= 1024 && u < units.length - 1) { s /= 1024; u++; }
    return `${s.toFixed(1)} ${units[u]}`;
}

function _candidatesFmtDur(ms) {
    if (!ms) return '-';
    const sec = Math.floor(ms / 1000);
    return `${Math.floor(sec / 60)}:${(sec % 60).toString().padStart(2, '0')}`;
}

// Build a single <tr> for the candidates table. ``rowClass`` lets the
// manual-search renderer distinguish its rows from the auto-candidates
// rows (different click binding scope). ``showSourceBadge`` adds a small
// per-row source pill — used in hybrid "All sources" mode where the user
// otherwise can't tell which source a row came from.
// Display label for a candidate's filename. Encoded ``id||title`` sources
// (youtube/tidal/qobuz/hifi) carry the title after ``||`` — a '/' in that title
// is part of the name, NOT a path separator, so it must not be basename-split
// (issue #835: "YouSeeBIGGIRL/T:T" was showing as just "T:T"). Real file paths
// (Soulseek) keep the rightmost-segment basename.
function _ssShortFileLabel(filename) {
    if (!filename) return '-';
    if (filename.includes('||')) return filename.split('||').slice(1).join('||');
    return filename.split(/[/\\]/).pop();
}

function _renderCandidateRow(c, index, rowClass, showSourceBadge) {
    const shortFile = _ssShortFileLabel(c.filename);
    const qBadge = c.quality
        ? `<span class="candidates-quality-badge candidates-quality-${c.quality.toLowerCase()}">${c.quality.toUpperCase()}</span>`
        : '';
    const sourceBadge = (showSourceBadge && c.source)
        ? `<span class="candidates-source-badge" title="Source">${escapeHtml(c.source)}</span> `
        : '';
    return `<tr class="${rowClass}">
        <td class="candidates-col-index">${index + 1}</td>
        <td class="candidates-col-file" title="${escapeHtml(c.filename || '')}">${sourceBadge}${escapeHtml(shortFile)}</td>
        <td class="candidates-col-quality">${qBadge}${c.bitrate ? ` ${c.bitrate}kbps` : ''}</td>
        <td class="candidates-col-size">${_candidatesFmtSize(c.size)}</td>
        <td class="candidates-col-duration">${_candidatesFmtDur(c.duration)}</td>
        <td class="candidates-col-user" title="Queue: ${c.queue_length || 0} | Slots: ${c.free_upload_slots || 0}">${
            // only SOULSEEK peers are messageable (torrent/youtube "usernames" aren't Soulseek users)
            (c.username && (!c.source || /soulseek/i.test(String(c.source))))
                ? `<button type="button" class="chat-user-link" data-chat-msg-user="${escapeHtml(c.username).replace(/"/g, '&quot;')}" title="Message this user on Soulseek">${escapeHtml(c.username)}</button>`
                : escapeHtml(c.username || '-')
        }</td>
        <td class="candidates-col-action"><button class="candidates-download-btn" data-index="${index}" title="Download this file">⬇</button></td>
    </tr>`;
}

function _renderCandidatesModal(data) {
    let overlay = document.getElementById('candidates-modal-overlay');
    if (overlay) overlay.remove();

    const trackName = data.track_info?.name || 'Unknown Track';
    const trackArtist = data.track_info?.artist || 'Unknown Artist';
    const candidates = data.candidates || [];
    const errorMsg = data.error_message || '';
    const downloadMode = data.download_mode || 'soulseek';
    const availableSources = Array.isArray(data.available_sources) ? data.available_sources : [];
    // Hybrid mode shows the dropdown; everything else implies a single source.
    const isHybrid = downloadMode === 'hybrid';

    let tableRows = '';
    if (candidates.length === 0) {
        tableRows = `<tr><td colspan="7" style="text-align:center; color: rgba(255,255,255,0.5); padding: 30px;">
            No candidates were found during search.</td></tr>`;
    } else {
        // Auto-candidates only show source badges in hybrid mode (where the
        // user can't infer source from the dropdown).
        candidates.forEach((c, i) => {
            tableRows += _renderCandidateRow(c, i, 'candidates-row-auto', isHybrid);
        });
    }

    // ----- Manual search bar -----
    let sourceControl;
    if (isHybrid && availableSources.length > 0) {
        const optionsHtml = ['<option value="all">All sources</option>']
            .concat(availableSources.map(s =>
                `<option value="${escapeHtml(s.id)}">${escapeHtml(s.label)}</option>`
            ))
            .join('');
        sourceControl = `<select class="candidates-manual-source" id="candidates-manual-source">${optionsHtml}</select>`;
    } else {
        // Single-source mode — render a small static label, not a dropdown.
        const onlySrc = availableSources[0];
        const label = onlySrc ? onlySrc.label : (downloadMode || 'configured source');
        sourceControl = `<span class="candidates-manual-source-label">Searching ${escapeHtml(label)}</span>`;
    }

    const manualSearchHtml = `
        <div class="candidates-manual-search">
            <div class="candidates-manual-search-header">Manual search</div>
            <div class="candidates-manual-search-controls">
                <input type="text"
                       class="candidates-manual-search-input"
                       id="candidates-manual-search-input"
                       placeholder="Search, or paste a Tidal / Qobuz / Deezer link..."
                       maxlength="300" />
                ${sourceControl}
                <button class="candidates-manual-search-btn"
                        id="candidates-manual-search-btn"
                        disabled>Search</button>
            </div>
            <div class="candidates-manual-search-hint" id="candidates-manual-search-hint">Type at least 2 characters</div>
            <div class="candidates-manual-search-results" id="candidates-manual-search-results"></div>
        </div>`;

    overlay = document.createElement('div');
    overlay.id = 'candidates-modal-overlay';
    overlay.className = 'candidates-modal-overlay';
    overlay.onclick = (e) => { if (e.target === overlay) closeCandidatesModal(); };
    overlay.innerHTML = `
        <div class="candidates-modal">
            <div class="candidates-modal-header">
                <div>
                    <h2 class="candidates-modal-title">Search Results</h2>
                    <div class="candidates-modal-subtitle">${escapeHtml(trackName)} — ${escapeHtml(trackArtist)}</div>
                </div>
                <button class="candidates-modal-close" onclick="closeCandidatesModal()">&#x2715;</button>
            </div>
            <div class="candidates-modal-body">
                ${errorMsg ? `<div class="candidates-error-summary">${escapeHtml(errorMsg)}</div>` : ''}
                ${manualSearchHtml}
                <div class="candidates-auto-section">
                    <div class="candidates-count">${candidates.length} candidate${candidates.length !== 1 ? 's' : ''} found${candidates.length > 0 ? ' but none passed filters' : ''}</div>
                    <div class="candidates-table-wrapper">
                        <table class="candidates-table">
                            <thead><tr>
                                <th>#</th><th>File</th><th>Quality</th><th>Size</th><th>Duration</th><th>User</th><th></th>
                            </tr></thead>
                            <tbody>${tableRows}</tbody>
                        </table>
                    </div>
                </div>
            </div>
        </div>`;

    document.body.appendChild(overlay);
    requestAnimationFrame(() => overlay.classList.add('visible'));

    // Bind auto-candidate download buttons (existing behavior, scoped to
    // .candidates-row-auto so manual-search rows don't double-trigger).
    overlay.querySelectorAll('.candidates-row-auto .candidates-download-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            const idx = parseInt(btn.dataset.index);
            const c = candidates[idx];
            if (c) downloadCandidate(data.task_id, c, trackName);
        });
    });

    // Wire manual search controls.
    _wireManualSearch(overlay, data.task_id, trackName, isHybrid);
}

// Manual-search wiring — input/button/dropdown. Kept separate from
// _renderCandidatesModal so the existing render path stays readable and
// any future refactor can lift this into its own module.
function _wireManualSearch(overlay, taskId, trackName, isHybrid) {
    const input = overlay.querySelector('#candidates-manual-search-input');
    const button = overlay.querySelector('#candidates-manual-search-btn');
    const hint = overlay.querySelector('#candidates-manual-search-hint');
    const resultsContainer = overlay.querySelector('#candidates-manual-search-results');
    const sourceSelect = overlay.querySelector('#candidates-manual-source');
    if (!input || !button || !resultsContainer) return;

    // Aggregated results across all source streams for the current query.
    // Cleared at the start of each new search.
    let currentResults = [];
    let inFlight = false;
    let abortController = null;

    const updateButtonState = () => {
        const q = (input.value || '').trim();
        const tooShort = q.length < 2;
        button.disabled = tooShort || inFlight;
        if (hint) {
            if (tooShort) {
                hint.textContent = 'Type at least 2 characters';
                hint.style.display = '';
            } else {
                hint.style.display = 'none';
            }
        }
    };

    const _renderTableShell = (query) => {
        resultsContainer.innerHTML = `
            <div class="candidates-manual-search-status" id="candidates-manual-search-status">Searching...</div>
            <div class="candidates-table-wrapper" style="display: none;" id="candidates-manual-table-wrapper">
                <table class="candidates-table">
                    <thead><tr>
                        <th>#</th><th>File</th><th>Quality</th><th>Size</th><th>Duration</th><th>User</th><th></th>
                    </tr></thead>
                    <tbody id="candidates-manual-tbody"></tbody>
                </table>
            </div>`;
    };

    const _appendRows = (newCandidates, query) => {
        if (!newCandidates || newCandidates.length === 0) return;
        const startIdx = currentResults.length;
        currentResults = currentResults.concat(newCandidates);

        const wrapper = resultsContainer.querySelector('#candidates-manual-table-wrapper');
        const tbody = resultsContainer.querySelector('#candidates-manual-tbody');
        const statusEl = resultsContainer.querySelector('#candidates-manual-search-status');
        if (!tbody || !wrapper) return;

        let rowsHtml = '';
        newCandidates.forEach((c, i) => {
            rowsHtml += _renderCandidateRow(c, startIdx + i, 'candidates-row-manual', isHybrid);
        });
        tbody.insertAdjacentHTML('beforeend', rowsHtml);
        wrapper.style.display = '';
        if (statusEl) {
            statusEl.textContent = `${currentResults.length} result${currentResults.length !== 1 ? 's' : ''} so far...`;
        }

        // Wire newly-appended buttons
        tbody.querySelectorAll('.candidates-download-btn').forEach(btn => {
            if (btn._candidatesWired) return;
            btn._candidatesWired = true;
            btn.addEventListener('click', () => {
                const idx = parseInt(btn.dataset.index);
                const c = currentResults[idx];
                if (c) downloadCandidate(taskId, c, trackName);
            });
        });
    };

    const _setStatus = (text) => {
        const statusEl = resultsContainer.querySelector('#candidates-manual-search-status');
        if (statusEl) statusEl.textContent = text;
    };

    const _setError = (msg) => {
        resultsContainer.innerHTML = `<div class="candidates-manual-search-error">${escapeHtml(msg)}</div>`;
    };

    const runSearch = async () => {
        const q = (input.value || '').trim();
        if (q.length < 2 || inFlight) return;

        if (abortController) {
            try { abortController.abort(); } catch (_) { }
        }
        abortController = new AbortController();

        const source = sourceSelect ? sourceSelect.value : 'all';
        inFlight = true;
        button.disabled = true;
        const originalLabel = button.textContent;
        button.textContent = 'Searching...';
        currentResults = [];
        _renderTableShell(q);

        try {
            const resp = await fetch(`/api/downloads/task/${encodeURIComponent(taskId)}/manual-search`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ query: q, source: source }),
                signal: abortController.signal,
            });
            if (!resp.ok) {
                let errMsg = 'Search failed';
                try {
                    const payload = await resp.json();
                    if (payload && payload.error) errMsg = payload.error;
                } catch (_) { }
                _setError(errMsg);
                return;
            }

            const reader = resp.body.getReader();
            const decoder = new TextDecoder();
            let buffer = '';
            const errors = [];

            while (true) {
                const { value, done } = await reader.read();
                if (done) break;
                buffer += decoder.decode(value, { stream: true });

                let lineEnd;
                while ((lineEnd = buffer.indexOf('\n')) >= 0) {
                    const line = buffer.slice(0, lineEnd).trim();
                    buffer = buffer.slice(lineEnd + 1);
                    if (!line) continue;
                    let msg;
                    try { msg = JSON.parse(line); } catch (_) { continue; }

                    if (msg.type === 'source_results') {
                        _appendRows(msg.candidates || [], q);
                    } else if (msg.type === 'source_error') {
                        errors.push(`${msg.source}: ${msg.error}`);
                    } else if (msg.type === 'done') {
                        if (currentResults.length === 0) {
                            const errorNote = errors.length
                                ? `<div class="candidates-manual-search-empty-note">${errors.length} source${errors.length !== 1 ? 's' : ''} failed</div>`
                                : '';
                            resultsContainer.innerHTML = `
                                <div class="candidates-manual-search-empty">No manual search results for "${escapeHtml(q)}"</div>
                                ${errorNote}`;
                        } else {
                            _setStatus(`${currentResults.length} result${currentResults.length !== 1 ? 's' : ''}`);
                        }
                    }
                }
            }
        } catch (err) {
            if (err.name === 'AbortError') return;
            console.error('Manual search failed:', err);
            _setError('Search request failed');
        } finally {
            inFlight = false;
            button.textContent = originalLabel;
            updateButtonState();
        }
    };

    input.addEventListener('input', updateButtonState);
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !button.disabled) {
            e.preventDefault();
            runSearch();
        }
    });
    button.addEventListener('click', runSearch);

    updateButtonState();
}

async function downloadCandidate(taskId, candidate, trackName) {
    if (!await showConfirmDialog({ title: 'Download File', message: `Download this file as "${trackName}"?\n\n${candidate.filename?.split(/[/\\]/).pop() || 'Unknown file'}\nfrom ${candidate.username || 'Unknown user'}`, confirmText: 'Download' })) return;
    try {
        const resp = await fetch(`/api/downloads/task/${encodeURIComponent(taskId)}/download-candidate`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(candidate)
        });
        const result = await resp.json();
        if (result.success) {
            closeCandidatesModal();
            showToast(result.message || 'Download initiated', 'success');
        } else {
            showToast(`Failed: ${result.error}`, 'error');
        }
    } catch (err) {
        console.error('Error initiating manual download:', err);
        showToast('Failed to initiate download', 'error');
    }
}

async function approveQuarantineFromDownloadRow(button) {
    const entryId = button?.dataset?.entryId || '';
    const taskId = button?.dataset?.taskId || '';
    if (!entryId) {
        showToast('Open Quarantine to approve this file.', 'warning');
        return;
    }

    const confirmed = await showConfirmDialog({
        title: 'Approve Quarantined File',
        message: 'Import this quarantined file and skip quarantine checks for this approved pass?',
        confirmText: 'Approve & Import',
        cancelText: 'Cancel',
    });
    if (!confirmed) return;

    const originalText = button.textContent;
    button.disabled = true;
    button.textContent = 'Approving...';
    try {
        const response = await fetch(`/api/quarantine/${encodeURIComponent(entryId)}/approve`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: taskId }),
        });
        const data = await response.json();
        if (data.success) {
            showToast('Approved quarantined file. Re-running post-processing.', 'success');
        } else {
            showToast(`Approve failed: ${data.error || 'Unknown error'}`, 'error');
            button.disabled = false;
            button.textContent = originalText;
        }
    } catch (error) {
        showToast(`Approve failed: ${error.message}`, 'error');
        button.disabled = false;
        button.textContent = originalText;
    }
}

// Quarantine actions (Listen / Accept & Import / Search) now live in the
// track-detail modal (static/track-detail.js), which a quarantined row opens
// via _ensureCandidatesClickListener + dataset.detailOpen.

function closeCandidatesModal() {
    const overlay = document.getElementById('candidates-modal-overlay');
    if (overlay) {
        overlay.classList.remove('visible');
        setTimeout(() => overlay.remove(), 300);
    }
}

function _downloadModalBundleProgressPercent(bundle) {
    if (!bundle) return 0;
    const raw = bundle.progress_percent ?? bundle.progress ?? 0;
    let progress = Number(raw);
    if (!Number.isFinite(progress)) progress = 0;
    if (progress <= 1) progress *= 100;
    return Math.max(0, Math.min(100, Math.round(progress)));
}

function _downloadModalFormatBytes(bytes) {
    const value = Number(bytes);
    if (!Number.isFinite(value) || value <= 0) return '';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let size = value;
    let unit = 0;
    while (size >= 1024 && unit < units.length - 1) {
        size /= 1024;
        unit += 1;
    }
    const decimals = size >= 10 || unit === 0 ? 0 : 1;
    return `${size.toFixed(decimals)} ${units[unit]}`;
}

function _downloadModalFormatSpeed(bytesPerSecond) {
    const formatted = _downloadModalFormatBytes(bytesPerSecond);
    return formatted ? `${formatted}/s` : '';
}

function _downloadModalSourceLabel(source) {
    const labels = {
        torrent: 'Torrent',
        usenet: 'Usenet',
        soulseek: 'Soulseek',
        youtube: 'YouTube',
        tidal: 'Tidal',
        qobuz: 'Qobuz',
        hifi: 'HiFi',
        deezer_dl: 'Deezer',
        amazon: 'Amazon',
        lidarr: 'Lidarr',
        soundcloud: 'SoundCloud'
    };
    const key = String(source || '').toLowerCase();
    return labels[key] || (source ? String(source) : 'Release');
}

function _downloadModalBundleStateLabel(state) {
    const labels = {
        searching: 'searching for release',
        selecting: 'choosing a release',
        queued: 'release queued',
        downloading: 'downloading release',
        staging: 'staging files',
        staged: 'matching tracks',
        fallback: 'falling back to per-track',
        failed: 'release failed'
    };
    const key = String(state || '').toLowerCase();
    return labels[key] || (state ? String(state).replace(/_/g, ' ') : 'downloading release');
}

function _downloadModalBundleProgressText(bundle) {
    const percent = _downloadModalBundleProgressPercent(bundle);
    const source = _downloadModalSourceLabel(bundle && bundle.source);
    const state = _downloadModalBundleStateLabel(bundle && bundle.state);
    const release = bundle && bundle.release ? ` - ${bundle.release}` : '';
    // The search/selection phases used to render as dead air (#1156): show
    // the query being searched and how many releases came back.
    const stateKey = String((bundle && bundle.state) || '').toLowerCase();
    const query = bundle && bundle.query && !bundle.release && (stateKey === 'searching' || stateKey === 'selecting')
        ? ` — "${bundle.query}"` : '';
    const found = bundle && bundle.count != null && stateKey === 'selecting'
        ? ` · ${bundle.count} release${bundle.count === 1 ? '' : 's'}` : '';
    const speed = _downloadModalFormatSpeed(bundle && bundle.speed);
    const size = _downloadModalFormatBytes(bundle && bundle.size);
    const detail = speed || size ? ` (${[speed, size].filter(Boolean).join(' of ')})` : '';
    return `${source} ${state} ${percent}%${release}${query}${found}${detail}`;
}

function processModalStatusUpdate(playlistId, data) {
    // This function contains ALL the existing polling logic from startModalDownloadPolling
    // Extracted so it can be called from both individual and batched polling
    const process = activeDownloadProcesses[playlistId];
    if (!process) {
        console.debug(`⚠️ [Status Update] No process found for ${playlistId}, skipping update`);
        return;
    }

    if (data.error) {
        console.error(`❌ [Status Update] Error for ${playlistId}: ${data.error}`);
        return;
    }

    // ENHANCED: Validate response data to prevent UI corruption
    if (!data || typeof data !== 'object') {
        console.error(`❌ [Status Update] Invalid data for ${playlistId}:`, data);
        return;
    }

    // ENHANCED: Validate task data structure
    if (data.tasks && !Array.isArray(data.tasks)) {
        console.error(`❌ [Status Update] Invalid tasks data for ${playlistId} - not an array:`, data.tasks);
        return;
    }

    console.debug(`📊 [Status Update] Processing update for ${playlistId}: phase=${data.phase}, tasks=${(data.tasks || []).length}`);
    _patchOverlayActive();


    // a batch cancelled on the server (downloads page, a card, anywhere but
    // this modal's own Cancel All) ends here. no phase branch below took
    // 'cancelled', and the one that tried sat inside the complete/error
    // check, so it could never run: the modal read "running" until the
    // server reaped the batch five minutes later, then polled it forever
    // (#1384). first, too, so a cancel never reads as "Download complete!"
    if (data.phase === 'cancelled') {
        if (process.status !== 'cancelled') {
            process.status = 'cancelled';
            const cancelBtn = document.getElementById(`cancel-all-btn-${playlistId}`);
            if (cancelBtn) cancelBtn.style.display = 'none';
            updatePlaylistCardUI(playlistId);

            // Reset YouTube playlist phase to 'discovered' if this is a YouTube playlist on cancel
            if (playlistId.startsWith('youtube_')) {
                const urlHash = playlistId.replace('youtube_', '');
                updateYouTubeCardPhase(urlHash, 'discovered');
                if (urlHash.startsWith('mirrored_')) {
                    updateMirroredCardPhase(urlHash, 'discovered');
                }
            }

            showToast(`Process cancelled for ${(process.playlist && process.playlist.name) || 'this download'}.`, 'info');
        }
        return;
    }

    if (data.phase === 'queued') {
        // Submitted to the executor but no worker has picked it up yet.
        // ``missing_download_executor`` is bounded (max_workers=3 by
        // default) so wishlist runs with N > 3 sub-batches park the
        // rest at this phase. Show distinct text so users don't think
        // 26 batches are all in-flight at once.
        const total = data.analysis_progress?.total || 0;
        const elText = document.getElementById(`analysis-progress-text-${playlistId}`);
        const elFill = document.getElementById(`analysis-progress-fill-${playlistId}`);
        if (elText) elText.textContent = `Queued — waiting for worker (${total} tracks)`;
        if (elFill) elFill.style.width = '0%';
    } else if (data.phase === 'analysis') {
        const progress = data.analysis_progress;
        const percent = progress.total > 0 ? (progress.processed / progress.total) * 100 : 0;
        document.getElementById(`analysis-progress-fill-${playlistId}`).style.width = `${percent}%`;
        document.getElementById(`analysis-progress-text-${playlistId}`).textContent =
            `${progress.processed}/${progress.total} tracks analyzed`;
        if (data.analysis_results) {
            updateTrackAnalysisResults(playlistId, data.analysis_results);
            // Update stats when we first get analysis results
            const foundCount = data.analysis_results.filter(r => r.found).length;
            const missingCount = data.analysis_results.filter(r => !r.found).length;
            document.getElementById(`stat-found-${playlistId}`).textContent = foundCount;
            document.getElementById(`stat-missing-${playlistId}`).textContent = missingCount;

            // Auto-save M3U file for playlists after analysis
            autoSavePlaylistM3U(playlistId);
        }
    } else if (data.phase === 'album_downloading') {
        const analysisFill = document.getElementById(`analysis-progress-fill-${playlistId}`);
        const analysisText = document.getElementById(`analysis-progress-text-${playlistId}`);
        if (analysisFill) analysisFill.style.width = '100%';
        if (analysisText) analysisText.textContent = 'Analysis complete!';

        const bundle = data.album_bundle || {};
        const percent = _downloadModalBundleProgressPercent(bundle);
        const downloadFill = document.getElementById(`download-progress-fill-${playlistId}`);
        const downloadText = document.getElementById(`download-progress-text-${playlistId}`);
        if (downloadFill) downloadFill.style.width = `${percent}%`;
        if (downloadText) {
            downloadText.textContent = _downloadModalBundleProgressText(bundle);
            downloadText.title = 'SoulSync downloads one album release first, then matches the selected tracks from the staged files. Click for live release status.';
            downloadText.classList.add('has-candidates');
            _ensureBundleClickListener(downloadText, playlistId);
        }

        // The pop-in (#1156) renders from these frames; keep the latest and
        // refresh an open one every 2s so the release search/grab narrates.
        _refreshBundlePopoverFromFrame(playlistId, bundle);

        const modal = document.getElementById(`download-missing-modal-${playlistId}`);
        if (modal) {
            modal.querySelectorAll('[id^="download-"]').forEach(statusEl => {
                if (!statusEl.id.startsWith(`download-${playlistId}-`)) return;
                if (!statusEl.textContent || statusEl.textContent === '-' || statusEl.textContent.includes('Pending')) {
                    statusEl.textContent = 'Waiting for release';
                    statusEl.classList.add('album-bundle-waiting');
                    statusEl.title = 'The album release is downloading first. Click for live release status.';
                }
                // Every waiting cell opens the bundle pop-in — there are no
                // per-track tasks during a release download, so this is the
                // only per-row affordance the phase can have.
                statusEl.classList.add('has-candidates');
                _ensureBundleClickListener(statusEl, playlistId);
            });
        }
    } else if (data.phase === 'downloading' || data.phase === 'complete' || data.phase === 'error') {
        // Leaving the album-bundle phase: a bundle pop-in for this batch has
        // nothing live to show anymore.
        if (_livePopoverBundleId === playlistId) _hideLivePopover();
        console.debug(`📊 [Status Update] Processing ${data.phase} phase for playlistId: ${playlistId}, tasks: ${(data.tasks || []).length}`);

        if (document.getElementById(`analysis-progress-fill-${playlistId}`).style.width !== '100%') {
            document.getElementById(`analysis-progress-fill-${playlistId}`).style.width = '100%';
            document.getElementById(`analysis-progress-text-${playlistId}`).textContent = 'Analysis complete!';
            if (data.analysis_results) {
                updateTrackAnalysisResults(playlistId, data.analysis_results);
                const foundCount = data.analysis_results.filter(r => r.found).length;
                const missingCount = data.analysis_results.filter(r => !r.found).length;
                document.getElementById(`stat-found-${playlistId}`).textContent = foundCount;
                document.getElementById(`stat-missing-${playlistId}`).textContent = missingCount;
            }
        }
        const missingTracks = (data.analysis_results || []).filter(r => !r.found);
        const missingCount = missingTracks.length;
        let completedCount = 0;
        let failedOrCancelledCount = 0;
        let notFoundCount = 0;

        // Verify modal exists before processing tasks
        const modal = document.getElementById(`download-missing-modal-${playlistId}`);
        if (!modal) {
            console.error(`❌ [Status Update] Modal not found: download-missing-modal-${playlistId}`);
            return;
        }

        // Update download progress text immediately when entering downloading phase
        // This handles the case where tasks array is empty or still being populated
        const downloadProgressText = document.getElementById(`download-progress-text-${playlistId}`);
        if (data.phase === 'downloading' && missingCount > 0 && (!data.tasks || data.tasks.length === 0)) {
            // No tasks yet, but we're in downloading phase with missing tracks
            if (downloadProgressText) {
                downloadProgressText.textContent = 'Preparing downloads...';
                console.log(`📥 [Download Phase] Preparing ${missingCount} downloads...`);
            }
        }

        (data.tasks || []).forEach(task => {
            const row = document.querySelector(`#download-missing-modal-${CSS.escape(playlistId)} tr[data-track-index="${task.track_index}"]`);
            if (!row) {
                console.debug(`❌ [Status Update] Row not found for playlistId: ${playlistId}, track_index: ${task.track_index}`);
                return;
            }

            // V2 SYSTEM: Check for persistent cancel state from backend
            const isV2Task = task.playlist_id !== undefined; // V2 tasks have playlist_id
            const cancelRequested = task.cancel_requested || false;
            const uiState = task.ui_state || 'normal';

            // Legacy protection for old system compatibility
            if (row.dataset.locallyCancelled === 'true' && !isV2Task) {
                failedOrCancelledCount++;
                return; // Only skip for legacy system tasks
            }

            // Mark row with V2 system info
            if (isV2Task) {
                row.dataset.useV2System = 'true';
                row.dataset.cancelRequested = cancelRequested.toString();
                row.dataset.uiState = uiState;
            }

            row.dataset.taskId = task.task_id;
            const statusEl = document.getElementById(`download-${playlistId}-${task.track_index}`);
            const actionsEl = document.getElementById(`actions-${playlistId}-${task.track_index}`);

            let statusText = '';
            let isQuarantinedTask = false;
            // V2 SYSTEM: Handle UI state override for cancelling tasks
            if (isV2Task && uiState === 'cancelling' && task.status !== 'cancelled') {
                statusText = '🔄 Cancelling...';
            } else {
                switch (task.status) {
                    case 'pending': statusText = '⏸️ Pending'; break;
                    case 'searching':
                        statusText = '🔍 Searching...';
                        // Quarantine-retry engine: show which attempt we're on
                        // ("retry 2/5") while it walks the next-best candidates.
                        if (task.retry_info) statusText += ` 🔁 retry ${task.retry_info}`;
                        break;
                    case 'downloading':
                        statusText = `⏬ Downloading... ${Math.round(task.progress || 0)}%`;
                        if (task.retry_info) statusText += ` 🔁 retry ${task.retry_info}`;
                        break;
                    case 'post_processing': statusText = '⌛ Processing...'; break;
                    case 'completed': {
                        statusText = '✅ Completed';
                        // Verification badge — how this file passed verification:
                        // verified = clean AcoustID pass; unverified = couldn't be
                        // hard-confirmed (cross-script/ambiguous/no fingerprint match);
                        // force_imported = accepted as best candidate after the retry
                        // budget was exhausted (version-mismatch fallback).
                        if (task.verification_status === 'force_imported') {
                            statusText += ' <span class="verif-badge verif-force" title="Force-imported: accepted as best available candidate after repeated mismatches (version-mismatch fallback). A library AcoustID scan reports these as informational.">⚑</span>';
                        } else if (task.verification_status === 'unverified') {
                            statusText += ' <span class="verif-badge verif-unverified" title="Imported but not hard-verified (AcoustID could not confirm — e.g. cross-script metadata or no fingerprint match).">⚠</span>';
                        } else if (task.verification_status === 'verified') {
                            statusText += ' <span class="verif-badge verif-ok" title="AcoustID verified: audio fingerprint matches the expected track.">✔</span>';
                        } else if (task.verification_status === 'human_verified') {
                            statusText += ' <span class="verif-badge verif-human" title="Human verified: you confirmed this file is the right track.">🛡✔</span>';
                        }
                        completedCount++;
                        break;
                    }
                    case 'not_found': statusText = '🔇 Not Found'; notFoundCount++; break;
                    case 'failed': {
                        // Distinguish quarantine outcomes from generic
                        // failures — the file is recoverable, not lost.
                        const _em = (task.error_message || '').toLowerCase();
                        if (_em.includes('integrity check failed') || _em.includes('bit depth filter') || _em.includes('verification failed') || _em.includes('quality filter') || _em.includes('audio guard') || _em.includes('silence guard') || _em.includes('quarantin')) {
                            isQuarantinedTask = true;
                            statusText = '🛡️ Quarantined';
                        } else {
                            statusText = '❌ Failed';
                        }
                        failedOrCancelledCount++;
                        break;
                    }
                    case 'cancelled': statusText = '🚫 Cancelled'; failedOrCancelledCount++; break;
                    // a source with a download cooldown has it (#2414): it
                    // waits there and starts by itself, see the Downloads page
                    case 'waiting_source': statusText = '⏳ Waiting'; break;
                    default: statusText = `⚪ ${task.status}`; break;
                }
            }

            if (statusEl) {
                statusEl.classList.remove('has-error-tooltip');
                statusEl.removeAttribute('title');
                statusEl.removeAttribute('data-error-msg');
                // Clear clickable/quarantine state each render; the failure
                // branch below re-adds it when still applicable. Without this a
                // task that flips failed/quarantined -> completed (e.g. after
                // Accept & Import) keeps a stale chooser on the cell.
                statusEl.classList.remove('has-candidates');
                delete statusEl.dataset.quarantineEntryId;
                delete statusEl.dataset.quarantineReason;
                delete statusEl.dataset.quarantineTrack;
                delete statusEl.dataset.detailOpen;
                delete statusEl.dataset.liveOpen;
                // statusText is static markup only; the verif-badge span is the
                // one case that needs HTML. Everything else stays textContent
                // (XSS-safe default).
                if (statusText.includes('class="verif-badge')) {
                    statusEl.innerHTML = statusText;
                } else {
                    statusEl.textContent = statusText;
                }
                // Visual-only hooks: the cell carries its state for the badge
                // styling, the row glows while a track is actively working.
                statusEl.dataset.state = isQuarantinedTask ? 'quarantined'
                    : (isV2Task && uiState === 'cancelling' ? 'cancelling' : task.status);
                row.classList.toggle('row-working',
                    ['searching', 'downloading', 'post_processing'].includes(task.status));

                if ((task.status === 'failed' || task.status === 'cancelled' || task.status === 'not_found' || task.status === 'waiting_source') && task.error_message) {
                    statusEl.classList.add('has-error-tooltip');
                    statusEl.dataset.errorMsg = task.error_message;
                    _ensureErrorTooltipListeners(statusEl);
                }
                // Completed rows are clickable into the rich track-detail modal
                // (play, location, AcoustID verdict, provenance).
                if (task.status === 'completed') {
                    statusEl.classList.add('has-candidates');
                    statusEl.dataset.taskId = task.task_id;
                    statusEl.dataset.detailOpen = '1';
                    _ensureCandidatesClickListener(statusEl);
                } else if (task.status === 'not_found' || task.status === 'failed' || task.status === 'cancelled') {
                    // Clickable to recover: quarantined -> track-detail modal
                    // (Listen / Accept / Search); plain failed/not-found ->
                    // straight to the search modal. detailOpen is set/cleared
                    // each render so a row that changes kind stays correct.
                    statusEl.classList.add('has-candidates');
                    statusEl.dataset.taskId = task.task_id;
                    if (isQuarantinedTask && task.quarantine_entry_id) {
                        statusEl.dataset.detailOpen = '1';
                    }
                    _ensureCandidatesClickListener(statusEl);
                } else if (_LIVE_POPOVER_STATUSES.includes(task.status)) {
                    // In-flight rows open the live pop-in (#1156): where it's
                    // searching, what it found, who it's pulling from.
                    statusEl.classList.add('has-candidates');
                    statusEl.dataset.taskId = task.task_id;
                    statusEl.dataset.liveOpen = '1';
                    _ensureCandidatesClickListener(statusEl);
                }
                // The pop-in renders from these frames; stash the latest and
                // refresh (or auto-close) an open one on every frame.
                statusEl._liveTask = task;
                _refreshLivePopoverFromFrame(task);
                console.debug(`✅ [Status Update] Updated track ${task.track_index} to: ${statusText}${isV2Task ? ' (V2)' : ''}`);
            } else {
                console.warn(`❌ [Status Update] Status element not found: download-${playlistId}-${task.track_index}`);
            }

            // V2 SYSTEM: Smart button management with persistent state awareness
            if (actionsEl && !['completed', 'failed', 'cancelled', 'not_found', 'post_processing'].includes(task.status)) {
                // Check if we're in a cancelling state
                if (isV2Task && uiState === 'cancelling') {
                    actionsEl.innerHTML = '<span style="color: #666;">Cancelling...</span>';
                } else {
                    // Create V2 cancel button for all active tasks
                    const onclickHandler = isV2Task ? 'cancelTrackDownloadV2' : 'cancelTrackDownload';
                    actionsEl.innerHTML = `<button class="cancel-track-btn" title="Cancel this download" onclick="${onclickHandler}('${playlistId}', ${task.track_index})">×</button>`;
                }
            } else if (actionsEl && task.status === 'failed' && isQuarantinedTask && task.quarantine_entry_id) {
                const entryId = escapeHtml(task.quarantine_entry_id);
                actionsEl.innerHTML = `<button class="approve-quarantine-inline-btn" data-entry-id="${entryId}" data-task-id="${escapeHtml(task.task_id)}" title="Approve quarantined file">Approve</button>`;
                const approveBtn = actionsEl.querySelector('.approve-quarantine-inline-btn');
                if (approveBtn) {
                    approveBtn.addEventListener('click', () => approveQuarantineFromDownloadRow(approveBtn));
                }
            } else if (actionsEl && ['completed', 'failed', 'cancelled', 'not_found', 'post_processing'].includes(task.status)) {
                actionsEl.innerHTML = '-'; // No actions available for terminal or processing states
            }
        });

        // ENHANCED: Validate worker counts from server data
        const serverActiveWorkers = data.active_count || 0;
        const maxWorkers = data.max_concurrent || 3;

        // V2 SYSTEM: Simplified worker counting - backend is authoritative
        // Count active tasks, excluding locally cancelled legacy tasks only
        const clientActiveWorkers = (data.tasks || []).filter(task => {
            const row = document.querySelector(`tr[data-track-index="${task.track_index}"]`);
            const isLegacyCancelled = row && row.dataset.locallyCancelled === 'true' && !row.dataset.useV2System;
            return ['searching', 'downloading', 'queued'].includes(task.status) && !isLegacyCancelled;
        }).length;

        // Log discrepancies for debugging
        if (serverActiveWorkers !== clientActiveWorkers) {
            console.warn(`🔍 [Worker Validation] ${playlistId}: server reports ${serverActiveWorkers} active, client sees ${clientActiveWorkers} active tasks`);

            // If server reports 0 but client sees active tasks, this might indicate ghost workers were fixed
            if (serverActiveWorkers === 0 && clientActiveWorkers > 0) {
                console.warn(`🚨 [Worker Validation] Server reports 0 workers but client sees ${clientActiveWorkers} active tasks - potential UI desync`);
            }
        }

        console.debug(`📊 [Worker Status] ${playlistId}: ${serverActiveWorkers}/${maxWorkers} active workers, ${clientActiveWorkers} client-side active tasks`);

        const totalFinished = completedCount + failedOrCancelledCount + notFoundCount;
        const progressPercent = missingCount > 0 ? (totalFinished / missingCount) * 100 : 0;
        document.getElementById(`download-progress-fill-${playlistId}`).style.width = `${progressPercent}%`;
        document.getElementById(`download-progress-text-${playlistId}`).textContent = `${completedCount}/${missingCount} completed (${progressPercent.toFixed(0)}%)`;
        document.getElementById(`stat-downloaded-${playlistId}`).textContent = completedCount;

        // Auto-save M3U file once when all downloads finish (not on every poll cycle).
        // Previously this fired on EVERY 2-second poll when completedCount > 0, flooding
        // the server with heavyweight M3U generation requests that exhausted Flask threads
        // and caused the batch status endpoint to hang — killing the poller.

        // CLIENT-SIDE COMPLETION: Only complete when ALL task rows in the UI reflect a terminal state.
        // Using totalFinished (derived from DOM updates in THIS render pass) prevents premature
        // completion when the server sends phase='complete' before all rows have been updated.
        const allTracksFinished = totalFinished >= missingCount && missingCount > 0 && totalFinished > 0;
        // Extra guard: require the server to also report no active tasks
        const serverHasActiveWork = (data.tasks || []).some(t =>
            ['downloading', 'searching', 'queued', 'pending', 'post_processing'].includes(t.status));
        if (allTracksFinished && !serverHasActiveWork && process.status !== 'complete') {
            console.log(`🎯 [Client Completion] All ${totalFinished}/${missingCount} tracks finished - completing modal locally`);

            // Hide cancel button and mark as complete
            document.getElementById(`cancel-all-btn-${playlistId}`).style.display = 'none';
            process.status = 'complete';
            _announceDownloadsFinished(playlistId, completedCount);
            updatePlaylistCardUI(playlistId);

            // Save M3U once on completion (not during progress polling)
            if (completedCount > 0) {
                autoSavePlaylistM3U(playlistId);
            }

            // Show the force download toggle again
            const forceToggleContainer = document.querySelector(`#force-download-all-${playlistId}`)?.closest('.force-download-toggle-container');
            if (forceToggleContainer) {
                forceToggleContainer.style.display = 'flex';
            }

            // Set album to downloaded status if this is an artist album
            if (playlistId.startsWith('artist_album_')) {
                const parts = playlistId.split('_');
                if (parts.length >= 4) {
                    const albumId = parts.slice(3).join('_');
                    setTimeout(() => setAlbumDownloadedStatus(albumId), 500); // Small delay to ensure UI updates
                }
            }

            // Update mirrored playlist card phase on client-side completion
            if (playlistId.startsWith('youtube_')) {
                const urlHash = playlistId.replace('youtube_', '');
                if (urlHash.startsWith('mirrored_')) {
                    updateMirroredCardPhase(urlHash, 'download_complete');
                }
            }

            // Auto-save final M3U file for playlists
            autoSavePlaylistM3U(playlistId);

            // Show completion message
            let completionParts = [`${completedCount} downloaded`];
            if (notFoundCount > 0) completionParts.push(`${notFoundCount} not found`);
            if (failedOrCancelledCount > 0) completionParts.push(`${failedOrCancelledCount} failed`);
            const completionMessage = `Download complete! ${completionParts.join(', ')}.`;
            showToast(completionMessage, 'success');

            // Refresh server playlists tab so it reflects newly synced tracks
            if (typeof loadServerPlaylists === 'function') {
                setTimeout(() => loadServerPlaylists(), 2000);
            }

            // Keep visible wishlist results open so failed tracks can be reviewed.
            if (playlistId === 'wishlist') {
                console.log('[Wishlist] Leaving completed wishlist modal open for failed-track review');
            }

            // Check if any other processes still need polling
            checkAndCleanupGlobalPolling();

            return; // Skip waiting for backend signal
        }

        // FIXED: Only trigger completion logic when backend actually reports batch as complete
        // Don't assume completion based on task counts - let backend determine when truly complete
        if (data.phase === 'complete' || data.phase === 'error') {
            // Enhanced check for background auto-processing for wishlist
            const isWishlist = (playlistId === 'wishlist');
            const isModalHidden = (process.modalElement && process.modalElement.style.display === 'none');
            const isAutoInitiated = data.auto_initiated || false; // Server indicates if batch was auto-started
            const isBackgroundWishlist = isWishlist && (isModalHidden || isAutoInitiated);

            // Note: Auto-show logic removed - wishlist modal visibility managed by user interaction only

            if (data.phase === 'error') {
                if (process.status !== 'complete') {
                    process.status = 'complete';
                    updatePlaylistCardUI(playlistId); // Update card to show ready for review

                    // Reset YouTube playlist phase to 'discovered' if this is a YouTube playlist on error
                    if (playlistId.startsWith('youtube_')) {
                        const urlHash = playlistId.replace('youtube_', '');
                        updateYouTubeCardPhase(urlHash, 'discovered');
                        if (urlHash.startsWith('mirrored_')) {
                            updateMirroredCardPhase(urlHash, 'discovered');
                        }
                    }

                    showToast(`Process for ${process.playlist.name} failed!`, 'error');
                }
            } else {
                if (process.status !== 'complete') {
                    process.status = 'complete';
                    updatePlaylistCardUI(playlistId); // Update card to show ready for review
                    // a wishlist run that had nothing to start says why (an empty
                    // list, or requests still waiting for approval)
                    if (isWishlist && data.error) showToast(data.error, 'info');
                    _announceDownloadsFinished(playlistId, completedCount);

                    // Update YouTube playlist phase to 'download_complete' if this is a YouTube playlist
                    if (playlistId.startsWith('youtube_')) {
                        const urlHash = playlistId.replace('youtube_', '');
                        updateYouTubeCardPhase(urlHash, 'download_complete');
                        if (urlHash.startsWith('mirrored_')) {
                            updateMirroredCardPhase(urlHash, 'download_complete');
                        }
                    }

                    // Update Tidal playlist phase to 'download_complete' if this is a Tidal playlist
                    if (playlistId.startsWith('tidal_')) {
                        const tidalPlaylistId = playlistId.replace('tidal_', '');
                        if (tidalPlaylistStates[tidalPlaylistId]) {
                            tidalPlaylistStates[tidalPlaylistId].phase = 'download_complete';
                            // Store the download process ID for potential modal rehydration
                            tidalPlaylistStates[tidalPlaylistId].download_process_id = process.batchId;
                            updateTidalCardPhase(tidalPlaylistId, 'download_complete');
                            console.log(`✅ [Status Complete] Updated Tidal playlist ${tidalPlaylistId} to download_complete phase`);
                        }
                    }

                    // Update Beatport chart phase to 'download_complete' if this is a Beatport chart
                    if (playlistId.startsWith('beatport_')) {
                        const urlHash = playlistId.replace('beatport_', '');
                        const state = youtubePlaylistStates[urlHash];

                        if (state && state.is_beatport_playlist) {
                            const chartHash = state.beatport_chart_hash || urlHash;

                            // Update frontend states
                            state.phase = 'download_complete';
                            state.download_process_id = process.batchId;
                            if (beatportChartStates[chartHash]) {
                                beatportChartStates[chartHash].phase = 'download_complete';
                            }

                            // Update card UI
                            updateBeatportCardPhase(chartHash, 'download_complete');

                            // Update backend state
                            try {
                                fetch(`/api/beatport/charts/update-phase/${chartHash}`, {
                                    method: 'POST',
                                    headers: { 'Content-Type': 'application/json' },
                                    body: JSON.stringify({
                                        phase: 'download_complete',
                                        download_process_id: process.batchId
                                    })
                                });
                            } catch (error) {
                                console.warn('⚠️ Error updating backend Beatport phase to download_complete:', error);
                            }

                            console.log(`✅ [Status Complete] Updated Beatport chart ${chartHash} to download_complete phase`);
                        }
                    }

                    // Handle background wishlist processing completion specially
                    if (isBackgroundWishlist) {
                        console.log(`🎉 Background wishlist processing complete: ${completedCount} downloaded, ${notFoundCount} not found, ${failedOrCancelledCount} failed`);

                        // Reset modal to idle state to prevent "complete" phase disruption
                        setTimeout(() => {
                            resetWishlistModalToIdleState();
                            // Server-side auto-processing will handle next cycle automatically
                        }, 500);

                        return; // Skip normal completion handling
                    }

                    // Show completion summary with wishlist stats (matching sync.py behavior)
                    let completionMessage = `Process complete for ${process.playlist.name}!`;
                    let messageType = 'success';

                    // Check for wishlist summary from backend (added when failed/cancelled tracks are processed)
                    if (data.wishlist_summary) {
                        const summary = data.wishlist_summary;
                        let summaryParts = [`Downloaded: ${completedCount}`];
                        if (notFoundCount > 0) summaryParts.push(`Not Found: ${notFoundCount}`);
                        if (failedOrCancelledCount > 0) summaryParts.push(`Failed: ${failedOrCancelledCount}`);
                        completionMessage = `Download process complete! ${summaryParts.join(', ')}.`;

                        if (summary.tracks_added > 0) {
                            completionMessage += ` Added ${summary.tracks_added} failed track${summary.tracks_added !== 1 ? 's' : ''} to wishlist for automatic retry.`;
                        } else if (summary.total_failed > 0) {
                            completionMessage += ` ${summary.total_failed} track${summary.total_failed !== 1 ? 's' : ''} could not be added to wishlist.`;
                            messageType = 'warning';
                        }
                    }

                    showToast(completionMessage, messageType);
                }
            }

            document.getElementById(`cancel-all-btn-${playlistId}`).style.display = 'none';

            // Mark process as complete and trigger cleanup check
            process.status = 'complete';
            updatePlaylistCardUI(playlistId);

            // Check if any other processes still need polling
            checkAndCleanupGlobalPolling();
        }
    }
}

function checkAndCleanupGlobalPolling() {
    // Check if any processes still need polling
    const hasActivePolling = Object.values(activeDownloadProcesses)
        .some(p => p.batchId && p.status === 'running');

    if (!hasActivePolling) {
        console.debug('🧹 [Cleanup] No more active processes, continuing polling');
        // Keep polling active - no need to stop
    }
}

// LEGACY FUNCTION: Keep for backward compatibility, but now uses global polling
function startModalDownloadPolling(playlistId) {
    const process = activeDownloadProcesses[playlistId];
    if (!process || !process.batchId) return;

    console.log(`🔄 [Legacy Polling] Starting polling for ${playlistId}, delegating to global poller`);

    // Clear any existing individual poller (cleanup)
    if (process.poller) {
        clearInterval(process.poller);
        process.poller = null;
    }

    // Mark process as running to be picked up by global poller
    process.status = 'running';
    updateMusicSyncTask({ active: true });

    // Start global polling if not already running
    startGlobalDownloadPolling();

    // Create dummy poller for backward compatibility with cleanup functions
    ensureLegacyCompatibility(playlistId);
}

// For backward compatibility with cleanup functions that expect process.poller
// Creates a dummy poller that will be cleaned up by the existing cleanup logic
function createLegacyPoller(playlistId) {
    const process = activeDownloadProcesses[playlistId];
    if (!process) return;

    // Create a dummy interval that just checks if the process is still active
    // This ensures existing cleanup logic that calls clearInterval(process.poller) works
    process.poller = setInterval(() => {
        // This dummy poller doesn't do anything - global poller handles updates
        if (!activeDownloadProcesses[playlistId] || process.status === 'complete') {
            clearInterval(process.poller);
            process.poller = null;
            return;
        }
    }, 5000); // Very infrequent check, just for cleanup compatibility
}

// Call this to create the legacy poller after starting global polling
function ensureLegacyCompatibility(playlistId) {
    const process = activeDownloadProcesses[playlistId];
    if (process && !process.poller) {
        createLegacyPoller(playlistId);
    }
}
async function updateModalWithLiveDownloadProgress() {
    try {
        if (!currentDownloadBatchId) return;

        // Fetch live download data from the downloads API
        const response = await fetch('/api/downloads/status');
        const downloadData = await response.json();

        if (downloadData.error) return;

        // Get all active and finished downloads
        const allDownloads = { ...(downloadData.active || {}), ...(downloadData.finished || {}) };

        // Update modal tracks that have active downloads
        const modalRows = document.querySelectorAll('.download-missing-modal tr[data-track-index]');

        for (const row of modalRows) {
            const taskId = row.dataset.taskId;
            if (!taskId) continue;

            // Find corresponding download by checking if filename/title matches
            const trackName = row.querySelector('.track-name')?.textContent?.trim();
            if (!trackName) continue;

            // Search for matching download
            for (const [downloadId, downloadInfo] of Object.entries(allDownloads)) {
                // Extract display title from filename (handle YouTube encoding)
                let downloadTitle = '';
                if (downloadInfo.filename) {
                    if ((downloadInfo.username === 'youtube' || downloadInfo.username === 'tidal' || downloadInfo.username === 'qobuz' || downloadInfo.username === 'hifi') && downloadInfo.filename.includes('||')) {
                        const parts = downloadInfo.filename.split('||');
                        downloadTitle = parts[1] || parts[0];
                    } else {
                        downloadTitle = downloadInfo.filename.split(/[\\/]/).pop();
                    }
                }

                // Simple matching - could be improved with better logic
                if (downloadTitle && trackName && (
                    downloadTitle.toLowerCase().includes(trackName.toLowerCase()) ||
                    trackName.toLowerCase().includes(downloadTitle.toLowerCase())
                )) {
                    // Update the track with live download progress
                    const statusElement = row.querySelector('.track-download-status');
                    const progress = downloadInfo.percentComplete || 0;
                    const state = downloadInfo.state || '';

                    if (statusElement && state.includes('InProgress') && progress > 0) {
                        statusElement.textContent = `⏬ Downloading... ${Math.round(progress)}%`;
                        statusElement.className = 'track-download-status download-downloading';
                    } else if (statusElement && (state.includes('Completed') || state.includes('Succeeded'))) {
                        statusElement.textContent = '✅ Completed';
                        statusElement.className = 'track-download-status download-complete';
                    }

                    break; // Found a match, stop searching
                }
            }
        }

    } catch (error) {
        // Silent fail - don't spam console during normal operation
    }
}

function toggleAllTrackSelections(playlistId, checked) {
    const tbody = document.getElementById(`download-tracks-tbody-${playlistId}`);
    if (!tbody) return;
    const checkboxes = tbody.querySelectorAll('.track-select-cb');
    checkboxes.forEach(cb => { cb.checked = checked; });
    updateTrackSelectionCount(playlistId);
}

function updateTrackSelectionCount(playlistId) {
    const tbody = document.getElementById(`download-tracks-tbody-${playlistId}`);
    if (!tbody) return;
    const allCbs = tbody.querySelectorAll('.track-select-cb');
    const checkedCbs = tbody.querySelectorAll('.track-select-cb:checked');
    const total = allCbs.length;
    const selected = checkedCbs.length;

    // Update selection count label
    const countLabel = document.getElementById(`track-selection-count-${playlistId}`);
    if (countLabel) {
        countLabel.textContent = `${selected} / ${total} tracks selected`;
    }

    // Update select-all checkbox state
    const selectAll = document.getElementById(`select-all-${playlistId}`);
    if (selectAll) {
        selectAll.checked = selected === total;
        selectAll.indeterminate = selected > 0 && selected < total;
    }

    // Update row dimming
    allCbs.forEach(cb => {
        const row = cb.closest('tr');
        if (row) row.classList.toggle('track-deselected', !cb.checked);
    });

    // Disable Begin Analysis and Add to Wishlist buttons when 0 selected
    const beginBtn = document.getElementById(`begin-analysis-btn-${playlistId}`);
    if (beginBtn) {
        beginBtn.disabled = selected === 0;
    }
    const wishlistBtn = document.getElementById(`add-to-wishlist-btn-${playlistId}`);
    if (wishlistBtn) {
        wishlistBtn.disabled = selected === 0;
    }
}

// a finished download changes what the library owns. pages that show "in
// library" badges (search) re-check on this; before it, search kept an album
// you'd just downloaded unbadged until a browser refresh (#1386)
function _announceDownloadsFinished(playlistId, completedCount) {
    if (!(completedCount > 0)) return;
    window.dispatchEvent(new CustomEvent('ss:downloads-finished', {
        detail: { playlistId, completed: completedCount },
    }));
}

// a batch the server no longer has is over: cancelled from the downloads
// page, or cleaned up as stale. the modal only hears about an end through a
// status update and a deleted batch never sends one, so it read "running"
// for good and the global poller asked for it every 2s (#1384). two misses
// in a row, so a batch caught mid-handover doesn't end early.
const _batchMissCounts = {};

function _vanishedBatchIds(requested, returned, misses) {
    const gone = [];
    for (const id of requested) {
        if (Object.prototype.hasOwnProperty.call(returned || {}, id)) {
            delete misses[id];
            continue;
        }
        misses[id] = (misses[id] || 0) + 1;
        if (misses[id] >= 2) {
            gone.push(id);
            delete misses[id];
        }
    }
    return gone;
}

function _endVanishedProcess(playlistId) {
    const process = playlistId ? activeDownloadProcesses[playlistId] : null;
    if (!process) return;
    // either way the poller stops asking for it
    process.batchGone = true;
    // a finished download the server reaped after its 5 minutes: nothing is
    // wrong, the modal stays viewable as it was
    if (process.status !== 'running') return;
    // still "running" with no batch behind it: it ended somewhere this page
    // never heard about (cancelled elsewhere, or finished while the tab was
    // hidden and the poller paused)
    process.status = 'cancelled';
    if (process.poller) {
        clearInterval(process.poller);
        process.poller = null;
    }
    const hidden = !process.modalElement || process.modalElement.style.display === 'none';
    if (hidden) {
        // the normal close: drops the process and its search/artist/discover
        // bubble, so reopening the playlist starts fresh
        closeDownloadMissingModal(playlistId);
    } else {
        showToast(`${(process.playlist && process.playlist.name) || 'This download'} is no longer running.`, 'info');
    }
}

async function cancelAllOperations(playlistId) {
    const process = activeDownloadProcesses[playlistId];
    if (!process) return;

    // Prevent multiple cancel all operations
    if (process.cancellingAll) {
        console.log(`⚠️ Cancel All already in progress for ${playlistId}`);
        return;
    }
    process.cancellingAll = true;

    console.log(`🚫 Cancel All clicked for playlist ${playlistId} - closing modal and cleaning up server`);

    showToast('Cancelling all operations and closing modal...', 'info');

    // Mark process as complete immediately so polling stops
    process.status = 'complete';

    // Stop any active polling
    if (process.poller) {
        clearInterval(process.poller);
        process.poller = null;
    }

    // Tell server to stop starting new downloads and clean up the batch
    if (process.batchId) {
        try {
            // Cancel the batch (stops new downloads from starting)
            const cancelResponse = await fetch(`/api/playlists/${process.batchId}/cancel_batch`, {
                method: 'POST'
            });
            if (cancelResponse.ok) {
                const cancelData = await cancelResponse.json();
                console.log(`✅ Server stopped new downloads for batch ${process.batchId}`);
            }
        } catch (error) {
            console.warn('Error during server batch cancel:', error);
        }
    }

    // Close the modal immediately - this will handle cleanup
    closeDownloadMissingModal(playlistId);

    showToast('Modal closed. Active downloads will finish in background.', 'success');
}

function resetToInitialState() {
    // Reset UI
    document.getElementById('begin-analysis-btn').style.display = 'inline-block';
    document.getElementById('start-downloads-btn').style.display = 'none';
    document.getElementById('cancel-all-btn').style.display = 'none';

    // Reset progress bars
    document.getElementById('analysis-progress-fill').style.width = '0%';
    document.getElementById('download-progress-fill').style.width = '0%';
    document.getElementById('analysis-progress-text').textContent = 'Ready to start';
    document.getElementById('download-progress-text').textContent = 'Waiting for analysis';

    // Reset stats
    document.getElementById('stat-found').textContent = '-';
    document.getElementById('stat-missing').textContent = '-';
    document.getElementById('stat-downloaded').textContent = '0';

    // Reset track table
    const tbody = document.getElementById('download-tracks-tbody');
    if (tbody) {
        const rows = tbody.querySelectorAll('tr');
        rows.forEach((row, index) => {
            const matchElement = row.querySelector('.track-match-status');
            const downloadElement = row.querySelector('.track-download-status');
            const actionsElement = row.querySelector('.track-actions');

            if (matchElement) {
                matchElement.textContent = '🔍 Pending';
                matchElement.className = 'track-match-status match-checking';
            }
            if (downloadElement) {
                downloadElement.textContent = '-';
                downloadElement.className = 'track-download-status';
            }
            if (actionsElement) {
                actionsElement.textContent = '-';
            }
        });
    }

    // Reset state
    activeAnalysisTaskId = null;
    analysisResults = [];
    missingTracks = [];
}

// ===============================
// NEW ATOMIC CANCEL SYSTEM V2
// ===============================

async function cancelTrackDownloadV2(playlistId, trackIndex) {
    /**
     * NEW ATOMIC CANCEL SYSTEM V2
     * 
     * - No optimistic UI updates
     * - Single API call handles everything atomically
     * - Backend is single source of truth for all state
     * - No race conditions or dual state management
     */
    const process = activeDownloadProcesses[playlistId];
    if (!process) {
        console.warn(`❌ [Cancel V2] No process found for playlist: ${playlistId}`);
        return;
    }

    const row = document.querySelector(`#download-missing-modal-${CSS.escape(playlistId)} tr[data-track-index="${trackIndex}"]`);
    if (!row) {
        console.warn(`❌ [Cancel V2] No row found for track index: ${trackIndex}`);
        return;
    }

    // Check if already in cancelling state
    const statusEl = document.getElementById(`download-${playlistId}-${trackIndex}`);
    const currentStatus = statusEl ? statusEl.textContent : '';

    if (currentStatus.includes('Cancelling') || currentStatus.includes('Cancelled')) {
        console.log(`⚠️ [Cancel V2] Task already being cancelled or cancelled: ${currentStatus}`);
        return;
    }

    console.log(`🎯 [Cancel V2] Starting atomic cancel: playlist=${playlistId}, track=${trackIndex}`);

    // V2 SYSTEM: Set temporary UI state - will be confirmed by server
    row.dataset.uiState = 'cancelling';

    // Show loading state only - no optimistic "cancelled" state
    if (statusEl) {
        statusEl.textContent = '🔄 Cancelling...';
    }

    // Disable the cancel button to prevent double-clicks
    const actionsEl = document.getElementById(`actions-${playlistId}-${trackIndex}`);
    if (actionsEl) {
        actionsEl.innerHTML = '<span style="color: #666;">Cancelling...</span>';
    }

    try {
        const response = await fetch('/api/downloads/cancel_task_v2', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                playlist_id: playlistId,
                track_index: trackIndex
            })
        });

        const data = await response.json();

        if (data.success) {
            console.log(`✅ [Cancel V2] Successfully cancelled: ${data.task_info.track_name}`);
            showToast(`Cancelled "${data.task_info.track_name}" and added to wishlist.`, 'success');

            // Let the status polling system update the UI with server truth
            // No manual UI updates - backend is authoritative

        } else {
            console.error(`❌ [Cancel V2] Cancel failed: ${data.error}`);
            showToast(`Cancel failed: ${data.error}`, 'error');

            // Reset UI to previous state on failure
            row.dataset.uiState = 'normal'; // Reset UI state
            if (statusEl) {
                statusEl.textContent = '❌ Cancel Failed';
            }
            if (actionsEl) {
                actionsEl.innerHTML = `<button class="cancel-track-btn" title="Cancel this download" onclick="cancelTrackDownloadV2('${playlistId}', ${trackIndex})">×</button>`;
            }
        }

    } catch (error) {
        console.error(`❌ [Cancel V2] Network/API error:`, error);
        showToast(`Cancel request failed: ${error.message}`, 'error');

        // Reset UI on network error
        row.dataset.uiState = 'normal'; // Reset UI state
        if (statusEl) {
            statusEl.textContent = '❌ Cancel Failed';
        }
        if (actionsEl) {
            actionsEl.innerHTML = `<button class="cancel-track-btn" title="Cancel this download" onclick="cancelTrackDownloadV2('${playlistId}', ${trackIndex})">×</button>`;
        }
    }
}

// ===============================
// LEGACY CANCEL SYSTEM (OLD)
// ===============================

async function cancelTrackDownload(playlistId, trackIndex) {
    const process = activeDownloadProcesses[playlistId];
    if (!process) return;

    const row = document.querySelector(`#download-missing-modal-${CSS.escape(playlistId)} tr[data-track-index="${trackIndex}"]`);
    if (!row) return;

    // Prevent double cancellation
    if (row.dataset.locallyCancelled === 'true') {
        return; // Already cancelled locally
    }

    const taskId = row.dataset.taskId;
    if (!taskId) {
        showToast('Task not started yet, cannot cancel.', 'warning');
        return;
    }

    // UI update for immediate feedback - mark as cancelled FIRST to prevent race conditions
    row.dataset.locallyCancelled = 'true';
    document.getElementById(`download-${playlistId}-${trackIndex}`).textContent = '🚫 Cancelling...';
    document.getElementById(`actions-${playlistId}-${trackIndex}`).innerHTML = '-';

    try {
        const response = await fetch('/api/downloads/cancel_task', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: taskId })
        });
        const data = await response.json();
        if (data.success) {
            // Update final UI state after successful cancellation
            document.getElementById(`download-${playlistId}-${trackIndex}`).textContent = '🚫 Cancelled';
            showToast('Download cancelled and added to wishlist.', 'info');
        } else {
            throw new Error(data.error);
        }
    } catch (error) {
        // Reset UI state if cancellation failed
        row.dataset.locallyCancelled = 'false';
        document.getElementById(`download-${playlistId}-${trackIndex}`).textContent = '❌ Cancel Failed';
        showToast(`Could not cancel task: ${error.message}`, 'error');
    }
}

// Find and REPLACE the old startPlaylistSyncFromModal function
async function startPlaylistSync(playlistId, syncModeOverride = null) {
    const startTime = Date.now();
    // Sync mode: prefer explicit override (e.g. from automation/discover code paths
    // that don't render the modal selector), else read the per-playlist <select>
    // rendered next to the Sync button, else default 'replace' to preserve
    // historical behavior for any caller that hasn't been updated yet.
    let syncMode = syncModeOverride;
    if (!syncMode) {
        const modeSelect = document.getElementById(`sync-mode-${playlistId}`);
        // Empty value = "use the Settings default" — send nothing so the
        // backend falls back to playlist_sync.mode (#792). Don't hardcode
        // 'replace' here or it shadows the global setting.
        syncMode = (modeSelect && modeSelect.value) || '';
    }
    if (syncMode && !['replace', 'reconcile', 'append'].includes(syncMode)) {
        syncMode = '';
    }
    console.log(`🚀 [${new Date().toTimeString().split(' ')[0]}] Starting sync for playlist: ${playlistId} (mode: ${syncMode || 'default(setting)'})`);
    const playlist = spotifyPlaylists.find(p => p.id === playlistId);
    if (!playlist) {
        console.error(`❌ Could not find playlist data for ID: ${playlistId}`);
        showToast('Could not find playlist data.', 'error');
        return;
    }
    console.log(`✅ Found playlist: ${playlist.name} with ${playlist.track_count || 'unknown'} tracks`);

    // Check if already syncing to prevent duplicate syncs
    if (activeSyncPollers[playlistId]) {
        showToast('Sync already in progress for this playlist', 'warning');
        return;
    }

    // Update button state immediately for user feedback
    const syncBtn = document.getElementById(`sync-btn-${playlistId}`);
    if (syncBtn) {
        syncBtn.disabled = true;
        syncBtn.textContent = '⏳ Syncing...';
    }

    // Ensure we have the full track list before starting
    const playlistMeta = spotifyPlaylists.find(p => p.id === playlistId);
    let tracks = playlistTrackCache[playlistId];
    const cacheStale = typeof playlistTrackCacheIsStale === 'function'
        && playlistTrackCacheIsStale(playlistId, playlistMeta);
    if (!tracks || cacheStale) {
        const trackFetchStart = Date.now();
        console.log(`🔄 [${new Date().toTimeString().split(' ')[0]}] ${cacheStale ? 'Cache stale' : 'Cache miss'} - fetching tracks for playlist ${playlistId}`);
        try {
            if (cacheStale && typeof invalidatePlaylistTrackCache === 'function') {
                invalidatePlaylistTrackCache(playlistId);
            }
            if (playlistId.startsWith('deezer_arl_') && typeof fetchAndCacheDeezerArlPlaylistTracks === 'function') {
                const deezerId = playlistId.replace('deezer_arl_', '');
                const fullPlaylist = await fetchAndCacheDeezerArlPlaylistTracks(playlistId, deezerId);
                tracks = fullPlaylist.tracks;
            } else if (typeof fetchAndCacheSpotifyPlaylistTracks === 'function' && !playlistId.startsWith('deezer_arl_')) {
                const fullPlaylist = await fetchAndCacheSpotifyPlaylistTracks(playlistId);
                tracks = fullPlaylist.tracks;
            } else {
                const fetchUrl = playlistId.startsWith('deezer_arl_')
                    ? `/api/deezer/arl-playlist/${playlistId.replace('deezer_arl_', '')}`
                    : `/api/spotify/playlist/${playlistId}`;
                const response = await fetch(fetchUrl);
                const fullPlaylist = await response.json();
                if (fullPlaylist.error) throw new Error(fullPlaylist.error);
                tracks = fullPlaylist.tracks;
                playlistTrackCache[playlistId] = tracks;
            }
            const trackFetchTime = Date.now() - trackFetchStart;
            console.log(`✅ [${new Date().toTimeString().split(' ')[0]}] Fetched and cached ${tracks.length} tracks (took ${trackFetchTime}ms)`);
        } catch (error) {
            console.error(`❌ Failed to fetch tracks:`, error);
            showToast(`Failed to fetch tracks for sync: ${error.message}`, 'error');
            return;
        }
    } else {
        console.log(`✅ [${new Date().toTimeString().split(' ')[0]}] Using cached tracks: ${tracks.length} tracks`);
    }

    // DON'T close the modal - let it show live progress like the GUI

    try {
        const syncStartTime = Date.now();
        console.log(`🔄 [${new Date().toTimeString().split(' ')[0]}] Making API call to /api/sync/start with ${tracks.length} tracks`);
        const response = await fetch('/api/sync/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                playlist_id: playlist.id,
                playlist_name: playlist.name,
                tracks: tracks, // Send the full track list
                image_url: playlist.image_url || '',
                sync_mode: syncMode
            })
        });

        const syncRequestTime = Date.now() - syncStartTime;
        console.log(`📡 [${new Date().toTimeString().split(' ')[0]}] API response status: ${response.status} (took ${syncRequestTime}ms)`);
        const data = await response.json();
        console.log(`📡 [${new Date().toTimeString().split(' ')[0]}] API response data:`, data);

        if (!data.success) throw new Error(data.error);

        const totalTime = Date.now() - startTime;
        console.log(`✅ [${new Date().toTimeString().split(' ')[0]}] Sync started successfully for "${playlist.name}" (total time: ${totalTime}ms)`);
        showToast(`Sync started for "${playlist.name}"`, 'success');

        // Show initial sync state in modal if open
        const modal = document.getElementById('playlist-details-modal') || document.getElementById('deezer-arl-playlist-details-modal');
        if (modal && modal.style.display !== 'none') {
            const statusDisplay = document.getElementById(`modal-sync-status-${playlist.id}`);
            if (statusDisplay) {
                statusDisplay.style.display = 'flex';
                console.log(`📊 [${new Date().toTimeString().split(' ')[0]}] Showing modal sync status for ${playlist.id}`);
            }
        }

        updateCardToSyncing(playlist.id, 0); // Initial state
        startSyncPolling(playlist.id);

    } catch (error) {
        console.error(`❌ Failed to start sync:`, error);
        showToast(`Failed to start sync: ${error.message}`, 'error');
        updateCardToDefault(playlist.id);
    }
}

// Add these new helper functions to script.js

function startSyncPolling(playlistId) {
    // Clear any existing poller for this playlist
    if (activeSyncPollers[playlistId]) {
        clearInterval(activeSyncPollers[playlistId]);
    }

    // Phase 5: Subscribe via WebSocket
    if (socketConnected) {
        socket.emit('sync:subscribe', { playlist_ids: [playlistId] });
        _syncProgressCallbacks[playlistId] = (data) => {
            if (data.status === 'syncing') {
                const progress = data.progress;
                updateCardToSyncing(playlistId, progress.progress, progress);
                updateModalSyncProgress(playlistId, progress);
            } else if (data.status === 'finished' || data.status === 'error' || data.status === 'cancelled') {
                stopSyncPolling(playlistId);
                updateCardToDefault(playlistId, data);
                closePlaylistDetailsModal();
            }
        };
    }

    // Start a new poller that checks every 2 seconds
    console.log(`🔄 Starting sync polling for playlist: ${playlistId}`);
    activeSyncPollers[playlistId] = setInterval(async () => {
        // Always poll — no dedicated WebSocket events for discovery progress
        try {
            console.log(`📊 Polling sync status for: ${playlistId}`);
            const response = await fetch(`/api/sync/status/${playlistId}`);
            const state = await response.json();
            console.log(`📊 Poll response:`, state);
            const playlistName = state.playlist_name || state.progress?.playlist_name || '';
            const syncFrame = { playlist_id: playlistId, playlist_name: playlistName, ...state };
            window.dispatchEvent(new CustomEvent('ss:sync-progress', { detail: syncFrame }));
            updateMusicSyncTask(syncFrame);

            if (state.status === 'syncing') {
                const progress = state.progress;
                console.log(`📊 Sync progress:`, progress);
                console.log(`   📊 Progress values: ${progress.progress}% | Total: ${progress.total_tracks} | Matched: ${progress.matched_tracks} | Failed: ${progress.failed_tracks}`);
                console.log(`   📊 Current step: "${progress.current_step}" | Current track: "${progress.current_track}"`);

                // Use the actual progress percentage from the sync service
                updateCardToSyncing(playlistId, progress.progress, progress);
                // Also update the modal if it's open
                updateModalSyncProgress(playlistId, progress);
            } else if (state.status === 'finished' || state.status === 'error' || state.status === 'cancelled') {
                console.log(`🏁 Sync completed with status: ${state.status}`);
                stopSyncPolling(playlistId);
                updateCardToDefault(playlistId, state);
                // Also update the modal if it's open
                closePlaylistDetailsModal(); closeDeezerArlPlaylistDetailsModal(); // Close modal on completion/error
            }
        } catch (error) {
            console.error(`❌ Error polling sync status for ${playlistId}:`, error);
            stopSyncPolling(playlistId);
            updateCardToDefault(playlistId, { status: 'error', error: 'Polling failed' });
        }
    }, 2000); // Poll every 2 seconds
    updateRefreshButtonState();
}

function stopSyncPolling(playlistId) {
    if (activeSyncPollers[playlistId]) {
        clearInterval(activeSyncPollers[playlistId]);
        delete activeSyncPollers[playlistId];
    }
    // Phase 5: Unsubscribe and clean up callback
    if (_syncProgressCallbacks[playlistId]) {
        if (socketConnected) socket.emit('sync:unsubscribe', { playlist_ids: [playlistId] });
        delete _syncProgressCallbacks[playlistId];
    }
    updateRefreshButtonState();
}

// Sync sidebar visibility helpers
function showSyncSidebar() {
    const sidebar = document.querySelector('.sync-sidebar');
    const contentArea = document.querySelector('.sync-content-area');
    if (sidebar && contentArea && window.innerWidth > 1300) {
        sidebar.style.display = '';
        contentArea.style.gridTemplateColumns = '2.5fr 0.75fr';
    }
}

function hideSyncSidebar() {
    const sidebar = document.querySelector('.sync-sidebar');
    const contentArea = document.querySelector('.sync-content-area');
    if (sidebar && contentArea) {
        sidebar.style.display = 'none';
        contentArea.style.gridTemplateColumns = '1fr';
    }
}

// Sequential Sync Functions
function startSequentialSync() {
    // Initialize manager if needed
    if (!sequentialSyncManager) {
        sequentialSyncManager = new SequentialSyncManager();
    }

    // Check if already running - if so, cancel
    if (sequentialSyncManager.isRunning) {
        sequentialSyncManager.cancel();
        return;
    }

    // Validate selection
    if (selectedPlaylists.size === 0) {
        showToast('No playlists selected for sync', 'error');
        return;
    }

    // Get playlist order from DOM to maintain display order
    const playlistCards = document.querySelectorAll('.playlist-card');
    const orderedPlaylistIds = [];

    playlistCards.forEach(card => {
        const playlistId = card.dataset.playlistId;
        if (selectedPlaylists.has(playlistId)) {
            orderedPlaylistIds.push(playlistId);
        }
    });

    console.log(`🚀 Starting sequential sync for ${orderedPlaylistIds.length} playlists`);

    // Show sidebar for sync progress
    showSyncSidebar();

    // Start sequential sync
    sequentialSyncManager.start(orderedPlaylistIds);

    // Disable playlist selection during sync
    disablePlaylistSelection(true);
}

function disablePlaylistSelection(disabled) {
    const checkboxes = document.querySelectorAll('.playlist-checkbox');
    checkboxes.forEach(checkbox => {
        checkbox.disabled = disabled;
    });
}

function hasActiveOperations() {
    const hasActiveSyncs = Object.keys(activeSyncPollers).length > 0;
    // Only check non-wishlist download processes for sync page refresh button
    const hasActiveDownloads = Object.entries(activeDownloadProcesses)
        .filter(([playlistId, process]) => playlistId !== 'wishlist') // Exclude wishlist
        .some(([_, process]) => process.status === 'running');
    const hasSequentialSync = sequentialSyncManager && sequentialSyncManager.isRunning;
    return hasActiveSyncs || hasActiveDownloads || hasSequentialSync;
}


function updateRefreshButtonState() {
    const refreshBtn = document.getElementById('spotify-refresh-btn');
    if (!refreshBtn) return;

    if (hasActiveOperations()) {
        refreshBtn.disabled = true;
        // Provide context-specific text
        const hasActiveSyncs = Object.keys(activeSyncPollers).length > 0;
        const hasSequentialSync = sequentialSyncManager && sequentialSyncManager.isRunning;
        if (hasActiveSyncs || hasSequentialSync) {
            refreshBtn.textContent = '🔄 Syncing...';
        } else {
            refreshBtn.textContent = '📥 Downloading...';
        }
    } else {
        refreshBtn.disabled = false;
        refreshBtn.textContent = '🔄 Refresh';
    }
}

function updateCardToSyncing(playlistId, percent, progress = null) {
    const card = document.querySelector(`.playlist-card[data-playlist-id="${playlistId}"]`);
    if (!card) return;

    const progressBar = card.querySelector('.sync-progress-indicator');
    progressBar.style.display = 'block';

    let progressText = 'Starting...';
    let actualPercent = percent || 0;

    if (progress) {
        // Create detailed progress text like the GUI
        const matched = progress.matched_tracks || 0;
        const failed = progress.failed_tracks || 0;
        const total = progress.total_tracks || 0;
        const currentStep = progress.current_step || 'Processing';

        // Calculate actual progress as processed/total, not just successful/total
        if (total > 0) {
            const processed = matched + failed;
            actualPercent = Math.round((processed / total) * 100);
            progressText = `${currentStep}: ${processed}/${total} (${matched} matched, ${failed} failed)`;
        } else {
            progressText = currentStep;
        }

        // If there's a current track being processed, show it
        if (progress.current_track) {
            progressText += ` - ${progress.current_track}`;
        }
    }

    // Build live status counter HTML (same as modal)
    let statusCounterHTML = '';
    if (progress && progress.total_tracks > 0) {
        const matched = progress.matched_tracks || 0;
        const failed = progress.failed_tracks || 0;
        const total = progress.total_tracks || 0;
        const processed = matched + failed;
        const percentage = total > 0 ? Math.round((processed / total) * 100) : 0;

        statusCounterHTML = `
            <div class="playlist-card-sync-status">
                <span class="sync-stat total-tracks">♪ ${total}</span>
                <span class="sync-separator">/</span>
                <span class="sync-stat matched-tracks">✓ ${matched}</span>
                <span class="sync-separator">/</span>
                <span class="sync-stat failed-tracks">✗ ${failed}</span>
                <span class="sync-stat percentage">(${percentage}%)</span>
            </div>
        `;
    }

    progressBar.innerHTML = `
        ${statusCounterHTML}
        <div class="progress-bar-sync">
            <div class="progress-fill-sync" style="width: ${actualPercent}%;"></div>
        </div>
        <div class="progress-text-sync">${progressText}</div>
    `;
}

function updateCardToDefault(playlistId, finalState = null) {
    const card = document.querySelector(`.playlist-card[data-playlist-id="${playlistId}"]`);
    if (!card) return;

    const progressBar = card.querySelector('.sync-progress-indicator');
    progressBar.style.display = 'none';
    progressBar.innerHTML = '';

    const statusEl = card.querySelector('.playlist-card-status');
    if (finalState) {
        if (finalState.status === 'finished') {
            statusEl.textContent = `Synced: Just now`;
            statusEl.className = 'playlist-card-status status-synced';

            // Check if any tracks were added to wishlist
            const wishlistCount = finalState.progress?.wishlist_added_count || finalState.result?.wishlist_added_count || 0;
            const unmatchedTracks = finalState.progress?.unmatched_tracks || finalState.result?.unmatched_tracks || [];
            const playlistName = card.querySelector('.playlist-card-name').textContent;

            if (wishlistCount > 0 && unmatchedTracks.length > 0) {
                const trackList = unmatchedTracks.map(t => `${t.artist} - ${t.name}`).join(', ');
                showToast(`Sync complete for "${playlistName}". ${wishlistCount} not found in library: ${trackList}`, 'warning');
            } else if (wishlistCount > 0) {
                showToast(`Sync complete for "${playlistName}". Added ${wishlistCount} missing track${wishlistCount > 1 ? 's' : ''} to wishlist.`, 'success');
            } else {
                showToast(`Sync complete for "${playlistName}"`, 'success');
            }
        } else {
            statusEl.textContent = `Sync Failed`;
            statusEl.className = 'playlist-card-status status-needs-sync'; // Or a new error class
            showToast(`Sync failed: ${finalState.error || 'Unknown error'}`, 'error');
        }
    }
}

// Update the modal's sync progress display (matches GUI functionality)
function updateModalSyncProgress(playlistId, progress) {
    const modal = document.getElementById('playlist-details-modal') || document.getElementById('deezer-arl-playlist-details-modal');
    if (modal && modal.style.display !== 'none') {
        console.log(`📊 Updating modal sync progress for ${playlistId}:`, progress);

        // Show sync status display
        const statusDisplay = document.getElementById(`modal-sync-status-${playlistId}`);
        if (statusDisplay) {
            statusDisplay.style.display = 'flex';

            // Update counters (matching GUI exactly)
            const totalEl = document.getElementById(`modal-total-${playlistId}`);
            const matchedEl = document.getElementById(`modal-matched-${playlistId}`);
            const failedEl = document.getElementById(`modal-failed-${playlistId}`);
            const percentageEl = document.getElementById(`modal-percentage-${playlistId}`);

            const total = progress.total_tracks || 0;
            const matched = progress.matched_tracks || 0;
            const failed = progress.failed_tracks || 0;

            if (totalEl) totalEl.textContent = total;
            if (matchedEl) {
                if (progress.duplicate_tracks > 0) {
                    const synced = progress.synced_tracks || (matched - progress.duplicate_tracks);
                    matchedEl.textContent = `${matched} (${synced} synced)`;
                    matchedEl.title = `${progress.duplicate_tracks} duplicate track${progress.duplicate_tracks === 1 ? '' : 's'} folded (already on playlist)`;
                } else {
                    matchedEl.textContent = matched;
                    matchedEl.removeAttribute('title');
                }
            }
            if (failedEl) failedEl.textContent = failed;

            // Calculate percentage like GUI
            if (total > 0) {
                const processed = matched + failed;
                const percentage = Math.round((processed / total) * 100);
                if (percentageEl) percentageEl.textContent = percentage;
            }

            console.log(`📊 Modal updated: ♪ ${total} / ✓ ${matched} / ✗ ${failed} (${Math.round((matched + failed) / total * 100)}%)`);
        } else {
            console.warn(`❌ Modal sync status display not found for ${playlistId}`);
        }
    } else {
        console.log(`📊 Modal not open for ${playlistId}, skipping update`);
    }
}


// Basic (Soulseek/download-source file) search lived here: the source chip
// row, performDownloadsSearch, displayDownloadsResults and the download,
// matched-download and stream handlers for its result cards. All of it is
// React's now — webui/src/routes/search/-basic.*.
//
// The three matchedDownload* handlers that were here never ran: they are
// declared again in wishlist-tools.js, which loads after this file, so those
// copies won. The live ones are what was ported.


// ===============================
// UTILITY FUNCTIONS
// ===============================

function showLoadingOverlay(message = 'Loading...') {
    const overlay = document.getElementById('loading-overlay');
    const messageElement = overlay.querySelector('.loading-message');
    messageElement.textContent = message;
    overlay.classList.remove('hidden');
}

function hideLoadingOverlay() {
    document.getElementById('loading-overlay').classList.add('hidden');
}

// ==================================================================================
// NOTIFICATION SYSTEM — Compact toasts + bell button + notification history panel
// ==================================================================================

const _notifState = {
    history: [],
    unreadCount: 0,
    panelOpen: false,
    currentToast: null,
    toastTimer: null,
    maxHistory: 50,
    filter: 'all',       // panel type filter: all | success | error | warning | info
    pending: [],         // toasts awaiting the fire-and-forget journal flush
    flushTimer: null,
    sysStats: null,      // last dashboard:stats frame — feeds the tray's system footer
    seeded: false,       // the panel was filled from the server journal once
    jobsOpen: false,     // Running now shows every job, not the first three
    openFamilies: {},    // runs of like notes the user opened up
    clockTimer: null,
    liveLast: null,      // the background-work strip's last answer: the bell opens on it
    liveAt: 0,           // when that answer came (Date.now())
    liveOpenedAt: 0,     // when the bell last opened: closed time isn't "not updating"
    liveMisses: 0,       // strip asks in a row that failed or timed out
    liveInFlight: false, // a strip ask is out: the next poll waits for it
    liveAsk: 0,          // which strip ask is the latest
    liveGen: 0,          // bumped by a pause/resume or a profile switch: older answers are dropped
};

// ── who is looking ───────────────────────────────────────────────────────────
// the panel is everyone's: their own notes, their own downloads, their own
// automations and imports. what the server is doing (system numbers, health,
// library scans, repair, the wishlist run, video jobs, other people's syncs)
// is the admins' (#2170). the server refuses those feeds to a member too; this
// keeps the panel from asking, and from drawing frames the socket still sends.
// the same rule the server activity button uses (shell/server-activity.ts).
function _notifViewerIsAdmin() {
    let ctx = null;
    try {
        ctx = typeof getCurrentProfileContext === 'function' ? getCurrentProfileContext() : null;
    } catch (e) { ctx = null; }
    return !!ctx && (ctx.isAdmin === true || ctx.profileId === 1);
}

// ── system status in the tray ────────────────────────────────────────────
// The dashboard's System Stats strip retired (Boulder: telemetry belongs
// where you act on it, not as a home-page section). The live numbers moved
// HERE: the tray footer shows downloads/speed/uptime/memory, and the bell
// wears a small second badge with the active-download count — the same
// at-a-glance signal the sidebar downloads button gives. Fed by the global
// dashboard:stats socket re-broadcast; refreshed once on panel open so a
// dead socket still shows current numbers.
window.addEventListener('ss:dashboard-stats', function (e) {
    _notifState.sysStats = e.detail || null;
    _updateNotifDlBadge();
    const host = document.querySelector('[data-notif-sys]');
    if (host) host.innerHTML = _notifSysHTML();
});

function _updateNotifDlBadge() {
    const el = document.getElementById('notif-bell-dl');
    if (!el) return;
    // the server-wide download count is an admin's number
    const n = (_notifViewerIsAdmin() && _notifState.sysStats && _notifState.sysStats.active_downloads) || 0;
    el.textContent = n > 99 ? '99+' : n;
    el.style.display = n > 0 ? '' : 'none';
}

function _notifSysHTML() {
    const s = _notifState.sysStats;
    if (!s || !_notifViewerIsAdmin()) return '';
    const bits = [];
    const dl = s.active_downloads || 0;
    bits.push('<button type="button" class="notif-sys-item notif-sys-item--link" ' +
        'onclick="navigateToPage(\'active-downloads\')" title="Open the download manager">' +
        _notifGlyphs.down + '<b>' + dl + '</b> downloading' +
        (dl > 0 && s.download_speed ? ' · ' + _escToast(String(s.download_speed)) : '') +
        '</button>');
    if (s.uptime) bits.push('<span class="notif-sys-item" title="Application runtime">' + _notifGlyphs.clock + 'up <b>' + _escToast(String(s.uptime)) + '</b></span>');
    if (s.memory_usage) {
        bits.push('<span class="notif-sys-item" title="System memory' +
            (s.process_memory ? ' — SoulSync uses ' + _escAttr(String(s.process_memory)) : '') + '">' + _notifGlyphs.chip + 'memory <b>' +
            _escToast(String(s.memory_usage)) + '</b></span>');
    }
    return bits.join('');
}

// ── whose panel this is ──────────────────────────────────────────────────────
// the panel's memory (notes, the system numbers) belongs to the profile it was
// filled for. switching profile without a reload used to leave the last
// profile's notes and an admin's uptime/memory footer standing in a member's
// panel (#2191): a new profile starts it over, from its own journal.
let _notifProfileId;
window.addEventListener('ss:webui-profile-context-changed', function () {
    let ctx = null;
    try {
        ctx = typeof getCurrentProfileContext === 'function' ? getCurrentProfileContext() : null;
    } catch (e) { ctx = null; }
    const id = ctx ? ctx.profileId : null;
    if (_notifProfileId === undefined) { _notifProfileId = id; return; }
    if (id === _notifProfileId) return;
    _notifProfileId = id;
    _notifResetForProfile();
});

function _notifResetForProfile() {
    _notifState.history = [];
    _notifState.unreadCount = 0;
    _notifState.pending = [];
    _notifState.sysStats = null;
    _notifState.seeded = false;
    _notifState.openFamilies = {};
    // the strip is the admins': another profile's never sees the last one's,
    // and an ask out from before the switch is dropped
    _notifLiveRestart();
    _notifState.liveLast = null;
    _notifState.liveMisses = 0;
    // and the frame on screen goes now: a member switched in on an open bell
    // never sees the admin's background work (#2170)
    const liveHost = document.querySelector('#notif-panel [data-notif-live-host]');
    if (liveHost) liveHost.innerHTML = '';
    if (_notifState.panelOpen && _notifViewerIsAdmin()) _seedNotifLive();
    try { _notifHealth = null; } catch (e) { /* not set up yet */ }
    _updateNotifBadge();
    _updateNotifDlBadge();
    const host = document.querySelector('[data-notif-sys]');
    if (host) host.innerHTML = _notifSysHTML();
    if (_notifState.panelOpen) _renderNotifFeed();
    _seedNotifPanelFromJournal();
    _seedNotifSys();
}

function _seedNotifSys() {
    if (!_notifViewerIsAdmin()) return;
    fetch('/api/system/stats').then(r => r.ok ? r.json() : null).then(data => {
        if (!data) return;
        _notifState.sysStats = data;
        _updateNotifDlBadge();
        const host = document.querySelector('[data-notif-sys]');
        if (host) host.innerHTML = _notifSysHTML();
    }).catch(() => {});
}

// Journal toasts to the server so a reflexive "Clear All" loses nothing —
// batched, fire-and-forget, never blocks the UI.
function _flushNotifJournal() {
    if (!_notifState.pending.length) return;
    const entries = _notifState.pending.splice(0, 50);
    fetch('/api/notifications/log', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ entries }), keepalive: true,
    }).catch(() => { /* journaling is best-effort */ });
}

function _queueNotifJournal(type, message) {
    _notifState.pending.push({ type, message });
    if (!_notifState.flushTimer) {
        _notifState.flushTimer = setInterval(_flushNotifJournal, 8000);
        window.addEventListener('beforeunload', _flushNotifJournal);
    }
    if (_notifState.pending.length >= 25) _flushNotifJournal();
}
const _recentToastKeys = new Map();

// ── glyphs ───────────────────────────────────────────────────────────────────
// drawn, not typed: ✓ ✕ ⚠ ℹ came out of whatever font had them, at four weights
const _NOTIF_SVG = (d) => `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${d}</svg>`;
const _notifIcons = {
    success: _NOTIF_SVG('<path d="M5 12.5l4.5 4.5L19 7.5"/>'),
    error: _NOTIF_SVG('<path d="M6 6l12 12M18 6L6 18"/>'),
    warning: _NOTIF_SVG('<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17.2v.3"/>'),
    info: _NOTIF_SVG('<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.6v.3"/>'),
};
const _notifGlyphs = {
    history: _NOTIF_SVG('<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5M12 7v5l3 2"/>'),
    clear: _NOTIF_SVG('<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>'),
    close: _NOTIF_SVG('<path d="M6 6l12 12M18 6L6 18"/>'),
    search: _NOTIF_SVG('<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>'),
    down: _NOTIF_SVG('<path d="M12 4v12M7 11l5 5 5-5M5 20h14"/>'),
    clock: _NOTIF_SVG('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'),
    chip: _NOTIF_SVG('<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>'),
};
// what each kind is called where a symbol alone would not say it
const _NOTIF_KIND_LABEL = { success: 'Done', error: 'Problem', warning: 'Warning', info: 'Info' };

// ── what a note is about ─────────────────────────────────────────────────────
// A file path inside a message wraps across three lines and pushes the reason
// off the end. The note shows the file's NAME in the sentence and keeps the
// whole path on its own line, cut from the left so the end stays readable, with
// a button to copy it.
const _NOTIF_PATH_RE = /(?:[A-Za-z]:\\|\\\\|\/)[^\s"'<>|:*?]+(?:[\\/][^"'<>|:*?\n]+?)*\.[A-Za-z0-9]{2,5}(?=$|[\s:,;)"'])/;

function _notifPathOf(message) {
    const hit = _NOTIF_PATH_RE.exec(String(message || ''));
    if (!hit) return null;
    const path = hit[0];
    if (!/[\\/].*[\\/]/.test(path)) return null;   // one separator is a date or a ratio, not a path
    const name = path.split(/[\\/]/).pop();
    return { path, name, index: hit.index };
}

// the sentence, with a path cut down to its file name in bold
function _notifMessageHTML(message) {
    const text = String(message == null ? '' : message);
    const found = _notifPathOf(text);
    if (!found) return _escToast(text);
    return _escToast(text.slice(0, found.index)) + '<b>' + _escToast(found.name) + '</b>'
        + _escToast(text.slice(found.index + found.path.length));
}

// notes that say the same thing about different things ("Downloaded X", then
// "Downloaded Y") are one family: numbers and quoted names are what differ
function _notifFamily(entry) {
    return entry.type + '|' + String(entry.message || '')
        .replace(/"[^"]*"|'[^']*'|“[^”]*”/g, '"…"')
        .replace(/\d+(?:[.,:]\d+)*/g, '#')
        .replace(/\s+/g, ' ').trim().toLowerCase().slice(0, 48);
}

function _notifCopy(text, done) {
    const finish = (ok) => { if (typeof done === 'function') done(ok); };
    try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(() => finish(true), () => finish(false));
            return;
        }
    } catch (e) { /* fall through to the old way */ }
    try {
        const area = document.createElement('textarea');
        area.value = text; area.style.position = 'fixed'; area.style.opacity = '0';
        document.body.appendChild(area); area.select();
        finish(document.execCommand('copy'));
        area.remove();
    } catch (e) { finish(false); }
}

// ── Active overlay-apply task (live via the 'overlay:progress' socket event) ────
// Surfaced two ways: a working indicator on the bell (visible without opening),
// and a pinned "Active" card at the top of the notification panel. _JOB on the
// server is the single source of truth for both manual + automation runs.
let _overlayTask = null;        // latest job state, or null when idle
let _overlayClearTimer = null;

function updateOverlayTask(data) {
    if (!data) return;
    if (_overlayClearTimer) { clearTimeout(_overlayClearTimer); _overlayClearTimer = null; }
    const active = data.running || data.phase === 'starting' || data.phase === 'running';
    if (active) {
        _overlayTask = data;
    } else if (data.phase === 'done' || data.phase === 'error') {
        _overlayTask = data;    // keep the final result on screen briefly, then clear
        _overlayClearTimer = setTimeout(() => { _overlayTask = null; _updateOverlayBell(); _patchOverlayActive(); }, 6000);
    } else {
        _overlayTask = null;    // idle
    }
    _updateOverlayBell();
    _patchOverlayActive();
}

// Pull current state on demand (panel open / page load) so we're accurate even if
// a socket event was missed or a job was already running before we connected.
function _seedOverlayTask() {
    fetch('/api/video/overlays/apply/status')
        .then(r => r.ok ? r.json() : null)
        .then(s => { if (s) updateOverlayTask(s); })
        .catch(() => {});
}

function _overlayTaskActive() {
    return !!(_overlayTask && (_overlayTask.running || _overlayTask.phase === 'starting' || _overlayTask.phase === 'running'));
}

// ── Music-side active tasks (automation, scans, repairs, sync/downloads) ─────
// Video already pins long jobs in the bell. These mirror the same standard for
// music jobs that already emit socket progress elsewhere in the app.
const _musicAutomationTasks = {};
const _musicRepairTasks = {};
let _musicWatchlistTask = null;
let _musicWatchlistClearTimer = null;
let _musicMediaScanTask = null;
let _musicMediaScanClearTimer = null;
let _musicWishlistTask = null;
let _musicWishlistClearTimer = null;
let _musicSyncPulse = null;
let _musicSyncClearTimer = null;
let _lastfmImportTask = null;
let _lastfmImportClearTimer = null;
let _lastfmImportCompletion = null;
let _listenbrainzImportTask = null;
let _listenbrainzImportClearTimer = null;
let _listenbrainzImportCompletion = null;

function _taskClampPct(value, fallback = 0) {
    let pct = Number(value);
    if (!Number.isFinite(pct)) pct = Number(fallback);
    if (!Number.isFinite(pct)) pct = 0;
    // Tolerate a 0-1 FRACTION, but never mistake an honest 1% for one (#1197).
    // `pct <= 1` meant a scan sitting at exactly 1 percent — the value every
    // long job reports for a while — was multiplied to 100, so the card read
    // "100%" while the counts underneath said 2,347 / 157,122. it corrected
    // itself at 2%, which is why it looked like another automation finishing
    // had caused it. an integer 1 is one percent; only a real fraction is <1.
    if (pct > 0 && pct < 1) pct *= 100;
    return Math.max(0, Math.min(100, Math.round(pct)));
}

function _taskHasPct(value) {
    return value != null && value !== '' && Number.isFinite(Number(value));
}

function _taskPct(done, total, phase) {
    const totalNum = Number(total);
    if (Number.isFinite(totalNum) && totalNum > 0) return _taskClampPct((Number(done) || 0) / totalNum * 100);
    return phase === 'done' || phase === 'finished' || phase === 'complete' ? 100 : null;
}

function _taskCount(value, fallback = 0) {
    const n = Number(value);
    return Number.isFinite(n) ? n : fallback;
}

function _taskCardHTML(title, pct, line, cls = '', actionHTML = '') {
    const safePct = _taskHasPct(pct) ? _taskClampPct(pct) : 0;
    return `
        <div class="${_taskCardClass(cls, pct)}">
            <div class="notif-active-head">
                <span class="notif-active-title">${_escToast(title)}</span>
                <span class="notif-active-pct">${_taskPctText(pct)}</span>
            </div>
            <div class="notif-active-bar"><div class="notif-active-fill" ${_taskFillStyle(pct, safePct)}></div></div>
            <div class="notif-active-sub">${line}${actionHTML}</div>
        </div>`;
}

function _taskCardClass(cls, pct) {
    return ['notif-active', cls ? `notif-active-${cls}` : '', _taskHasPct(pct) ? '' : 'notif-active-indeterminate']
        .filter(Boolean).join(' ');
}

function _taskPctText(pct) {
    return _taskHasPct(pct) ? `${_taskClampPct(pct)}%` : 'Active';
}

function _taskFillStyle(pct, safePct = _taskClampPct(pct)) {
    return _taskHasPct(pct) ? `style="width:${safePct}%"` : '';
}

function _notifActionHTML(label, page) {
    return `<button type="button" class="notif-active-link" onclick="navigateToPage('${_escAttr(page)}')">${_escToast(label)}</button>`;
}

function updateMusicAutomationTask(data) {
    if (!data) return;
    if (Object.keys(data).length === 0) {
        for (const aid of Object.keys(_musicAutomationTasks)) delete _musicAutomationTasks[aid];
        _updateOverlayBell();
        _patchOverlayActive();
        return;
    }
    for (const [aid, state] of Object.entries(data)) {
        if (!state) continue;
        const status = state.status || 'running';
        _musicAutomationTasks[aid] = { ...state, id: aid, updated_at: Date.now() };
        if (status === 'finished' || status === 'error') {
            const updatedAt = _musicAutomationTasks[aid].updated_at;
            setTimeout(() => {
                const cur = _musicAutomationTasks[aid];
                if (cur && cur.updated_at === updatedAt && cur.status !== 'running') {
                    delete _musicAutomationTasks[aid];
                    _updateOverlayBell();
                    _patchOverlayActive();
                }
            }, 30000);
        }
    }
    _updateOverlayBell();
    _patchOverlayActive();
}

function _musicAutomationActive() {
    return Object.values(_musicAutomationTasks).some(t => t && t.status === 'running');
}

function _musicAutomationActiveHTML() {
    return Object.values(_musicAutomationTasks).map(t => {
        if (!t) return '';
        const running = t.status === 'running';
        const pct = running ? (_taskHasPct(t.progress) ? _taskClampPct(t.progress) : null) : 100;
        const name = t.automation_name || t.name || t.action_type || 'Automation';
        const latest = Array.isArray(t.log) && t.log.length ? t.log[t.log.length - 1].text : '';
        const line = _escToast(t.phase || latest || (running ? 'Running' : t.status || 'Finished'));
        const cls = t.status === 'error' ? 'error' : (!running ? 'done' : '');
        return _taskCardHTML(`Automation: ${name}`, pct, line, cls, _notifActionHTML('Open Automations', 'automations'));
    }).join('');
}

function updateMusicRepairTask(data) {
    if (!data) return;
    if (Object.keys(data).length === 0) {
        for (const jobId of Object.keys(_musicRepairTasks)) delete _musicRepairTasks[jobId];
        _updateOverlayBell();
        _patchOverlayActive();
        return;
    }
    for (const [jobId, state] of Object.entries(data)) {
        if (!state) continue;
        _musicRepairTasks[jobId] = { ...state, id: jobId, updated_at: Date.now() };
        if (state.status === 'finished' || state.status === 'error') {
            const updatedAt = _musicRepairTasks[jobId].updated_at;
            setTimeout(() => {
                const cur = _musicRepairTasks[jobId];
                if (cur && cur.updated_at === updatedAt && cur.status !== 'running') {
                    delete _musicRepairTasks[jobId];
                    _updateOverlayBell();
                    _patchOverlayActive();
                }
            }, 12000);
        }
    }
    _updateOverlayBell();
    _patchOverlayActive();
}

function _musicRepairActive() {
    return Object.values(_musicRepairTasks).some(t => t && t.status === 'running');
}

function _musicRepairActiveHTML() {
    return Object.values(_musicRepairTasks).map(t => {
        if (!t) return '';
        const total = t.total || 0;
        const done = t.scanned || t.processed || 0;
        const rawPct = t.percent != null ? t.percent : (t.progress != null ? t.progress : _taskPct(done, total, t.status));
        const pct = _taskHasPct(rawPct) ? _taskClampPct(rawPct) : null;
        const cls = t.status === 'error' ? 'error' : (t.status === 'finished' ? 'done' : '');
        const line = `${(done || 0).toLocaleString()} / ${total ? total.toLocaleString() : '…'}` +
            (t.current_item ? ' · ' + _escToast(t.current_item) : '');
        // display_name is what the server has always sent (_repair_job_start in
        // web_server.py puts it in the progress state); this read the wrong key,
        // so every running job rendered as the same generic "Library
        // maintenance" card and four at once were indistinguishable (#1211).
        // t.id is the job_id and beats the generic label if a state ever lands
        // without a display name.
        const jobName = t.display_name || t.name || t.job_name || t.id || 'Library maintenance';
        // _taskCardHTML escapes the title itself, so no _escToast here.
        return _taskCardHTML(jobName, pct, line, cls, _notifActionHTML('Open Tools', 'tools'));
    }).join('');
}

function updateMusicWatchlistScanTask(data) {
    if (!data) return;
    if (_musicWatchlistClearTimer) { clearTimeout(_musicWatchlistClearTimer); _musicWatchlistClearTimer = null; }
    const active = data.status === 'scanning' || data.is_scanning || data.running;
    if (active) {
        _musicWatchlistTask = { ...data, updated_at: Date.now() };
    } else if (_musicWatchlistTask && (data.status === 'complete' || data.status === 'completed' || data.status === 'error')) {
        _musicWatchlistTask = { ...data, updated_at: Date.now() };
        _musicWatchlistClearTimer = setTimeout(() => { _musicWatchlistTask = null; _updateOverlayBell(); _patchOverlayActive(); }, 8000);
    } else if (!active) {
        _musicWatchlistTask = null;
    }
    _updateOverlayBell();
    _patchOverlayActive();
}

function _musicWatchlistActive() {
    return !!(_musicWatchlistTask && (_musicWatchlistTask.status === 'scanning' || _musicWatchlistTask.is_scanning || _musicWatchlistTask.running));
}

function _musicWatchlistActiveHTML() {
    const t = _musicWatchlistTask;
    if (!t) return '';
    const total = t.total_artists || t.total || 0;
    const done = t.processed_artists || t.processed || 0;
    const pct = _taskPct(done, total, t.status);
    const cls = t.status === 'error' ? 'error' : (!_musicWatchlistActive() ? 'done' : '');
    const line = total ? `${done} / ${total} artists` : (t.current_artist ? _escToast(t.current_artist) : 'Scanning watchlist');
    return _taskCardHTML('Scanning watchlist', pct, line, cls, _notifActionHTML('Open Watchlist', 'watchlist'));
}

function updateMusicMediaScanTask(data) {
    const s = data && (typeof data.status === 'object' ? data.status : data);
    if (!s) return;
    if (_musicMediaScanClearTimer) { clearTimeout(_musicMediaScanClearTimer); _musicMediaScanClearTimer = null; }
    const active = s.is_scanning || s.status === 'scanning' || s.phase === 'scanning';
    if (active) {
        _musicMediaScanTask = { ...s, updated_at: Date.now() };
    } else if (_musicMediaScanTask && (s.status === 'complete' || s.status === 'completed' || s.phase === 'complete')) {
        _musicMediaScanTask = { ...s, updated_at: Date.now(), phase: 'done' };
        _musicMediaScanClearTimer = setTimeout(() => { _musicMediaScanTask = null; _updateOverlayBell(); _patchOverlayActive(); }, 8000);
    } else {
        _musicMediaScanTask = null;
    }
    _updateOverlayBell();
    _patchOverlayActive();
}

function _musicMediaScanActive() {
    return !!(_musicMediaScanTask && (_musicMediaScanTask.is_scanning || _musicMediaScanTask.status === 'scanning' || _musicMediaScanTask.phase === 'scanning'));
}

function _musicMediaScanActiveHTML() {
    const t = _musicMediaScanTask;
    if (!t) return '';
    const active = _musicMediaScanActive();
    const rawPct = t.progress != null ? t.progress : t.percent;
    const pct = active ? (_taskHasPct(rawPct) ? _taskClampPct(rawPct) : null) : 100;
    const cls = t.error_message ? 'error' : (!_musicMediaScanActive() ? 'done' : '');
    const line = _escToast(t.current_item || t.phase || t.status || 'Updating library');
    return _taskCardHTML('Updating music library', pct, line, cls, _notifActionHTML('Open Tools', 'tools'));
}

function updateMusicWishlistTask(data) {
    if (!data) return;
    if (_musicWishlistClearTimer) { clearTimeout(_musicWishlistClearTimer); _musicWishlistClearTimer = null; }
    const hasActiveBatchSignal = data.active_batches != null;
    const activeBatches = Number(data.active_batches || 0);
    const active = !!data.is_auto_processing && (!hasActiveBatchSignal || activeBatches > 0);
    if (active) {
        _musicWishlistTask = { ...data, updated_at: Date.now() };
    } else if (_musicWishlistTask) {
        _musicWishlistTask = { ...data, is_auto_processing: false, updated_at: Date.now() };
        _musicWishlistClearTimer = setTimeout(() => { _musicWishlistTask = null; _updateOverlayBell(); _patchOverlayActive(); }, 8000);
    }
    _updateOverlayBell();
    _patchOverlayActive();
}

function _musicWishlistActive() {
    return !!(_musicWishlistTask && _musicWishlistTask.is_auto_processing);
}

function _musicWishlistActiveHTML() {
    const t = _musicWishlistTask;
    if (!t) return '';
    const pct = _musicWishlistActive() ? null : 100;
    const cls = _musicWishlistActive() ? '' : 'done';
    const activeBatches = Number(t.active_batches || 0);
    const line = _musicWishlistActive()
        ? (activeBatches ? `${activeBatches} wishlist batch${activeBatches === 1 ? '' : 'es'} running` : 'Processing queued wishlist tracks')
        : 'Wishlist processing finished';
    return _taskCardHTML('Processing wishlist', pct, line, cls, _notifActionHTML('Open Wishlist', 'wishlist'));
}

function updateMusicSyncTask(data) {
    if (_musicSyncClearTimer) { clearTimeout(_musicSyncClearTimer); _musicSyncClearTimer = null; }
    const incoming = data || {};
    const hasSyncList = Array.isArray(incoming.syncs);
    const hasProcessPayload = !!(incoming.playlist_id || incoming.playlist_name || incoming.progress);

    if (hasSyncList && !incoming.syncs.length && !hasProcessPayload) {
        _musicSyncPulse = null;
        _updateOverlayBell();
        _patchOverlayActive();
        return;
    }

    if (hasSyncList && incoming.syncs.length) {
        _musicSyncPulse = { ...incoming, processes: incoming.syncs, updated_at: Date.now() };
    } else {
        const previous = _musicSyncPulse || {};
        const previousProcesses = Array.isArray(previous.processes) ? previous.processes : [];
        const process = hasProcessPayload ? incoming : null;
        _musicSyncPulse = {
            ...previous,
            ...incoming,
            processes: process ? [process] : previousProcesses,
            updated_at: Date.now(),
        };
    }
    const terminal = ['finished', 'error', 'cancelled', 'complete'].includes(_musicSyncPulse.status);
    _musicSyncClearTimer = setTimeout(() => { _musicSyncPulse = null; _updateOverlayBell(); _patchOverlayActive(); }, terminal ? 12000 : 7000);
    _updateOverlayBell();
    _patchOverlayActive();
}

function _activeMusicDownloads() {
    return Object.entries(activeDownloadProcesses || {})
        .filter(([, p]) => p && p.status === 'running' && p.batchId)
        .map(([playlistId, p]) => ({ playlistId, ...p }));
}

function _syncProcessName(process) {
    const progress = process?.progress || {};
    return process?.playlist?.name || process?.playlistName || process?.playlist_name || process?.playlist_name
        || progress.playlist_name
        || process?.name || process?.playlist_id || process?.playlistId || 'Playlist';
}

function _syncProcessProgress(process) {
    const progress = process?.progress || {};
    const pct = progress.progress != null ? progress.progress : process?.percent;
    if (pct != null) return _taskClampPct(pct);
    const matched = progress.matched_tracks || process?.matched_tracks || 0;
    const failed = progress.failed_tracks || process?.failed_tracks || 0;
    const total = progress.total_tracks || process?.total_tracks || 0;
    if (total) return _taskClampPct(((matched + failed) / total) * 100);
    return process?.status === 'starting' ? 0 : null;
}

function _syncProcessLine(process) {
    const progress = process?.progress || {};
    const matched = progress.matched_tracks || process?.matched_tracks || 0;
    const failed = progress.failed_tracks || process?.failed_tracks || 0;
    const total = progress.total_tracks || process?.total_tracks || 0;
    const current = progress.current_track || process?.current_track || '';
    const step = progress.current_step || process?.current_step || process?.status || 'Syncing';
    const counts = total ? `${matched}/${total} matched${failed ? `, ${failed} failed` : ''}` : step;
    return _escToast(current ? `${step} · ${current}` : counts);
}

function _musicSyncSources() {
    const active = _activeMusicDownloads();
    if (active.length) return active;
    return Array.isArray(_musicSyncPulse?.processes) ? _musicSyncPulse.processes : [];
}

function _musicSyncActive() {
    return _musicSyncSources().length > 0;
}

function _musicSyncActiveHTML() {
    const sources = _musicSyncSources();
    if (!sources.length && !_musicSyncActive()) return '';
    const first = sources[0];
    const pct = sources.length ? _syncProcessProgress(first) : null;
    const title = sources.length === 1
        ? `Syncing ${_syncProcessName(first)}`
        : `Syncing ${sources.length} playlists`;
    const line = sources.length
        ? (sources.length === 1 ? _syncProcessLine(first) : sources.map(p => _escToast(_syncProcessName(p))).slice(0, 3).join(', '))
        : 'Playlist sync is running';
    return _taskCardHTML(title, pct, line, '', _notifActionHTML('Open Downloads', 'active-downloads'));
}

function updateLastfmListeningImportTask(data) {
    if (!data) return;
    if (_lastfmImportClearTimer) { clearTimeout(_lastfmImportClearTimer); _lastfmImportClearTimer = null; }
    const terminal = ['complete', 'error', 'cancelled'].includes(data.status);
    const active = !terminal && (data.running === true || data.status === 'running');
    if (active) {
        _lastfmImportCompletion = null;
        _lastfmImportTask = { ...data, updated_at: Date.now() };
    } else if (terminal || _lastfmImportTask) {
        // Status snapshots are persisted indefinitely and reloaded on panel open.
        // Replays must not restart the grace period or resurrect an expired card.
        const key = JSON.stringify([data.username, data.started_at, data.finished_at, data.status]);
        if (!_lastfmImportCompletion || _lastfmImportCompletion.key !== key) {
            // The importer writes naive UTC timestamps, not browser-local time.
            let stamp = String(data.finished_at || '').replace(' ', 'T');
            if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(stamp)) stamp += 'Z';
            const finished = Date.parse(stamp);
            _lastfmImportCompletion = {
                key,
                expiresAt: Math.min(Date.now(), Number.isFinite(finished) ? finished : Date.now()) + 10000,
            };
        }
        const remaining = _lastfmImportCompletion.expiresAt - Date.now();
        _lastfmImportTask = remaining > 0 ? { ...data, running: false, updated_at: Date.now() } : null;
        if (remaining > 0) {
            _lastfmImportClearTimer = setTimeout(() => {
                _lastfmImportClearTimer = null;
                _lastfmImportTask = null;
                _updateOverlayBell();
                _patchOverlayActive();
            }, remaining);
        }
    }
    _updateOverlayBell();
    _patchOverlayActive();
}

function _lastfmImportActive() {
    return !!(_lastfmImportTask && (_lastfmImportTask.running || _lastfmImportTask.status === 'running'));
}

function _lastfmImportActiveHTML() {
    const t = _lastfmImportTask;
    if (!t) return '';
    const active = _lastfmImportActive();
    const hasProgress = _taskHasPct(t.progress);
    const pct = active
        ? (hasProgress ? _taskClampPct(t.progress) : null)
        : (t.status === 'complete' ? 100 : (hasProgress ? _taskClampPct(t.progress) : null));
    const cls = t.status === 'error' ? 'error' : (!active ? 'done' : '');
    const inserted = Number(t.inserted || 0);
    const duplicates = Number(t.duplicates || 0);
    const total = Number(t.total_scrobbles || 0);
    const page = Number(t.page || 0);
    const totalPages = Number(t.total_pages || 0);
    const pageLine = page && totalPages ? ` · page ${page.toLocaleString()}/${totalPages.toLocaleString()}` : '';
    const line = active
        ? `${inserted.toLocaleString()} added${duplicates ? `, ${duplicates.toLocaleString()} skipped` : ''}${total ? ` · ${total.toLocaleString()} total` : ''}${pageLine}`
        : (t.status === 'error' ? _escToast(t.error || 'Last.fm import failed') : _escToast(t.phase || 'Last.fm listening is up to date'));
    return _taskCardHTML('Importing Last.fm listening', pct, line, cls, _notifActionHTML('Open Stats', 'stats'));
}

function updateListenbrainzListeningImportTask(data) {
    if (!data) return;
    if (_listenbrainzImportClearTimer) { clearTimeout(_listenbrainzImportClearTimer); _listenbrainzImportClearTimer = null; }
    const terminal = ['complete', 'error', 'cancelled'].includes(data.status);
    const active = !terminal && (data.running === true || data.status === 'running');
    if (active) {
        _listenbrainzImportCompletion = null;
        _listenbrainzImportTask = { ...data, updated_at: Date.now() };
    } else if (terminal || _listenbrainzImportTask) {
        const key = JSON.stringify([data.username, data.started_at, data.finished_at, data.status]);
        if (!_listenbrainzImportCompletion || _listenbrainzImportCompletion.key !== key) {
            let stamp = String(data.finished_at || '').replace(' ', 'T');
            if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(stamp)) stamp += 'Z';
            const finished = Date.parse(stamp);
            _listenbrainzImportCompletion = {
                key,
                expiresAt: Math.min(Date.now(), Number.isFinite(finished) ? finished : Date.now()) + 10000,
            };
        }
        const remaining = _listenbrainzImportCompletion.expiresAt - Date.now();
        _listenbrainzImportTask = remaining > 0 ? { ...data, running: false, updated_at: Date.now() } : null;
        if (remaining > 0) {
            _listenbrainzImportClearTimer = setTimeout(() => {
                _listenbrainzImportClearTimer = null;
                _listenbrainzImportTask = null;
                _updateOverlayBell();
                _patchOverlayActive();
            }, remaining);
        }
    }
    _updateOverlayBell();
    _patchOverlayActive();
}

function _listenbrainzImportActive() {
    return !!(_listenbrainzImportTask && (_listenbrainzImportTask.running || _listenbrainzImportTask.status === 'running'));
}

function _listenbrainzImportActiveHTML() {
    const t = _listenbrainzImportTask;
    if (!t) return '';
    const active = _listenbrainzImportActive();
    const hasProgress = _taskHasPct(t.progress);
    const pct = active
        ? (hasProgress ? _taskClampPct(t.progress) : null)
        : (t.status === 'complete' ? 100 : (hasProgress ? _taskClampPct(t.progress) : null));
    const cls = t.status === 'error' ? 'error' : (!active ? 'done' : '');
    const inserted = Number(t.inserted || 0);
    const duplicates = Number(t.duplicates || 0);
    const total = Number(t.total_scrobbles || t.total_listens || 0);
    const page = Number(t.page || 0);
    const totalPages = Number(t.total_pages || 0);
    const pageLine = page && totalPages ? ` · page ${page.toLocaleString()}/${totalPages.toLocaleString()}` : '';
    const line = active
        ? `${inserted.toLocaleString()} added${duplicates ? `, ${duplicates.toLocaleString()} skipped` : ''}${total ? ` · ${total.toLocaleString()} total` : ''}${pageLine}`
        : (t.status === 'error' ? _escToast(t.error || 'ListenBrainz import failed') : _escToast(t.phase || 'ListenBrainz listening is up to date'));
    return _taskCardHTML('Importing ListenBrainz listening', pct, line, cls, _notifActionHTML('Open Stats', 'stats'));
}

function _musicTasksActive() {
    if (!_notifViewerIsAdmin()) return _memberTasksActive();
    return _musicAutomationActive() || _musicRepairActive() || _musicWatchlistActive()
        || _musicMediaScanActive() || _musicWishlistActive() || _musicSyncActive()
        || _lastfmImportActive() || _listenbrainzImportActive();
}

function _musicActiveHTML() {
    if (!_notifViewerIsAdmin()) return _memberActiveHTML();
    return _musicAutomationActiveHTML() + _musicSyncActiveHTML() + _musicWishlistActiveHTML()
        + _lastfmImportActiveHTML() + _listenbrainzImportActiveHTML() + _musicWatchlistActiveHTML() + _musicMediaScanActiveHTML() + _musicRepairActiveHTML();
}

// a member's Running now (#2170): only what is theirs. their own automations
// (the server sends a member nothing else), the downloads this page started,
// and their listening imports. the unscoped sync pulse lists everyone's
// playlists, so a member's sync card reads their own downloads only.
function _memberSyncActiveHTML() {
    const sources = _activeMusicDownloads();
    if (!sources.length) return '';
    const first = sources[0];
    const title = sources.length === 1
        ? `Downloading ${_syncProcessName(first)}`
        : `Downloading ${sources.length} playlists`;
    const line = sources.length === 1
        ? _syncProcessLine(first)
        : sources.map(p => _escToast(_syncProcessName(p))).slice(0, 3).join(', ');
    return _taskCardHTML(title, _syncProcessProgress(first), line, '', _notifActionHTML('Open Downloads', 'active-downloads'));
}

function _memberTasksActive() {
    return _musicAutomationActive() || _activeMusicDownloads().length > 0
        || _lastfmImportActive() || _listenbrainzImportActive();
}

function _memberActiveHTML() {
    return _musicAutomationActiveHTML() + _memberSyncActiveHTML()
        + _lastfmImportActiveHTML() + _listenbrainzImportActiveHTML();
}

function _seedMusicAutomationTask() {
    fetch('/api/automations/progress')
        .then(r => r.ok ? r.json() : null)
        .then(s => { if (s) updateMusicAutomationTask(s); })
        .catch(() => {});
}

function _seedMusicDownloadTask() {
    fetch('/api/active-processes')
        .then(r => r.ok ? r.json() : null)
        .then(s => {
            if (!s || !Array.isArray(s.active_processes)) return;
            const batches = s.active_processes.filter(p => p.type === 'batch');
            if (batches.length) updateMusicSyncTask({ active: true, processes: batches });
        })
        .catch(() => {});
}

function _seedMusicRepairTask() {
    fetch('/api/repair/progress')
        .then(r => r.ok ? r.json() : null)
        .then(s => { if (s) updateMusicRepairTask(s); })
        .catch(() => {});
}

function _seedMusicMediaScanTask() {
    fetch('/api/scan/status')
        .then(r => r.ok ? r.json() : null)
        .then(s => { if (s) updateMusicMediaScanTask(s); })
        .catch(() => {});
}

function _seedLastfmImportTask() {
    fetch('/api/lastfm/listening-import/status')
        .then(r => r.ok ? r.json() : null)
        .then(s => { if (s && s.success) updateLastfmListeningImportTask(s); })
        .catch(() => {});
}

function _seedListenbrainzImportTask() {
    fetch('/api/listenbrainz/listening-import/status')
        .then(r => r.ok ? r.json() : null)
        .then(s => { if (s && s.success) updateListenbrainzListeningImportTask(s); })
        .catch(() => {});
}

// the server's own jobs: an admin's to watch (#2170)
function _adminTasksActive() {
    return _notifViewerIsAdmin()
        && (_overlayTaskActive() || _colSyncTaskActive() || _colArtTaskActive() || _videoBulkTaskActive());
}

function _updateOverlayBell() {
    const btn = document.getElementById('notif-bell-btn');
    if (btn) btn.classList.toggle('notif-bell-working', _adminTasksActive() || _musicTasksActive());
    _ensureTaskPolling();
}

// Insurance while any task is active: re-seed from the status endpoints every
// 12s so a missed final socket event (tab throttled, socket hiccup) can never
// strand an Active card in its last "running" state. Stops itself when idle.
let _taskPollTimer = null;
function _ensureTaskPolling() {
    const active = _adminTasksActive() || _musicTasksActive();
    if (active && !_taskPollTimer) {
        _taskPollTimer = setInterval(_seedNotifTasks, 12000);
    } else if (!active && _taskPollTimer) {
        clearInterval(_taskPollTimer);
        _taskPollTimer = null;
    }
}

// ── Active artwork-refresh task ('collections:artwork' socket event) ───────────
let _colArtTask = null;
let _colArtClearTimer = null;

function updateCollectionArtTask(data) {
    if (!data) return;
    if (_colArtClearTimer) { clearTimeout(_colArtClearTimer); _colArtClearTimer = null; }
    const active = data.running || data.phase === 'starting' || data.phase === 'running';
    if (active) {
        _colArtTask = data;
    } else if (data.phase === 'done' || data.phase === 'error') {
        _colArtTask = data;    // keep the final result on screen briefly, then clear
        _colArtClearTimer = setTimeout(() => { _colArtTask = null; _updateOverlayBell(); _patchOverlayActive(); }, 6000);
    } else {
        _colArtTask = null;    // idle
    }
    _updateOverlayBell();
    _patchOverlayActive();
}

function _seedCollectionArtTask() {
    fetch('/api/video/collections/posters/regenerate/status')
        .then(r => r.ok ? r.json() : null)
        .then(s => { if (s) updateCollectionArtTask(s); })
        .catch(() => {});
}

function _colArtTaskActive() {
    return !!(_colArtTask && (_colArtTask.running || _colArtTask.phase === 'starting' || _colArtTask.phase === 'running'));
}

function _colArtActiveHTML() {
    const t = _colArtTask;
    if (!t) return '';
    const total = _taskCount(t.total), done = _taskCount(t.done);
    const pct = _taskPct(done, total, t.phase);
    let line, cls = '';
    if (t.phase === 'done') { line = `Done · ${t.rendered || 0} rendered` + (t.failed ? `, ${t.failed} failed` : ''); cls = 'done'; }
    else if (t.phase === 'error') { line = 'Failed: ' + _escToast(t.error || 'error'); cls = 'error'; }
    else line = `${done} / ${total || '…'}` + (t.name ? ' · ' + _escToast(t.name) : '');
    return `
        <div class="${_taskCardClass(cls, pct)}">
            <div class="notif-active-head"><span class="notif-active-title">Refreshing collection artwork</span><span class="notif-active-pct">${_taskPctText(pct)}</span></div>
            <div class="notif-active-bar"><div class="notif-active-fill" ${_taskFillStyle(pct)}></div></div>
            <div class="notif-active-sub">${line}</div>
        </div>`;
}

// ── Active bulk-metadata task ('video:bulk' socket event) ──────────────────────
// The library grid's multi-select bar shows inline progress while you watch;
// this card covers the job when you navigate away mid-run.
let _videoBulkTask = null;
let _videoBulkClearTimer = null;

function updateVideoBulkTask(data) {
    if (!data) return;
    if (_videoBulkClearTimer) { clearTimeout(_videoBulkClearTimer); _videoBulkClearTimer = null; }
    const active = data.running || data.phase === 'starting' || data.phase === 'running';
    if (active) {
        _videoBulkTask = data;
    } else if (data.phase === 'done' || data.phase === 'error') {
        _videoBulkTask = data;    // keep the final result on screen briefly, then clear
        _videoBulkClearTimer = setTimeout(() => { _videoBulkTask = null; _updateOverlayBell(); _patchOverlayActive(); }, 6000);
    } else {
        _videoBulkTask = null;    // idle
    }
    _updateOverlayBell();
    _patchOverlayActive();
}

function _seedVideoBulkTask() {
    fetch('/api/video/bulk/status')
        .then(r => r.ok ? r.json() : null)
        .then(s => { if (s) updateVideoBulkTask(s); })
        .catch(() => {});
}

function _videoBulkTaskActive() {
    return !!(_videoBulkTask && (_videoBulkTask.running || _videoBulkTask.phase === 'starting' || _videoBulkTask.phase === 'running'));
}

function _videoBulkActiveHTML() {
    const t = _videoBulkTask;
    if (!t) return '';
    const total = _taskCount(t.total), done = _taskCount(t.done);
    const pct = _taskPct(done, total, t.phase);
    let line, cls = '';
    if (t.phase === 'done') { line = `Done · ${t.ok || 0} updated` + (t.failed ? `, ${t.failed} failed` : ''); cls = 'done'; }
    else if (t.phase === 'error') { line = 'Failed: ' + _escToast(t.error || 'error'); cls = 'error'; }
    else line = `${done} / ${total || '…'}`;
    const title = t.label ? _escToast(t.label) : 'Bulk metadata edit';
    return `
        <div class="${_taskCardClass(cls, pct)}">
            <div class="notif-active-head"><span class="notif-active-title">${title}</span><span class="notif-active-pct">${_taskPctText(pct)}</span></div>
            <div class="notif-active-bar"><div class="notif-active-fill" ${_taskFillStyle(pct)}></div></div>
            <div class="notif-active-sub">${line}</div>
        </div>`;
}

// ── Active collection-sync task ('collections:sync' socket event) ──────────────
// Same treatment as the overlay job: bell working indicator + a pinned Active
// card. Covers the studio's "Sync all" AND the nightly automation (one _JOB).
let _colSyncTask = null;
let _colSyncClearTimer = null;

function updateCollectionSyncTask(data) {
    if (!data) return;
    if (_colSyncClearTimer) { clearTimeout(_colSyncClearTimer); _colSyncClearTimer = null; }
    const active = data.running || data.phase === 'starting' || data.phase === 'running';
    if (active) {
        _colSyncTask = data;
    } else if (data.phase === 'done' || data.phase === 'error') {
        _colSyncTask = data;    // keep the final result on screen briefly, then clear
        _colSyncClearTimer = setTimeout(() => { _colSyncTask = null; _updateOverlayBell(); _patchOverlayActive(); }, 6000);
    } else {
        _colSyncTask = null;    // idle
    }
    _updateOverlayBell();
    _patchOverlayActive();
}

function _seedCollectionSyncTask() {
    fetch('/api/video/collections/sync/status')
        .then(r => r.ok ? r.json() : null)
        .then(s => { if (s) updateCollectionSyncTask(s); })
        .catch(() => {});
}

function _colSyncTaskActive() {
    return !!(_colSyncTask && (_colSyncTask.running || _colSyncTask.phase === 'starting' || _colSyncTask.phase === 'running'));
}

function _colSyncActiveHTML() {
    const t = _colSyncTask;
    if (!t) return '';
    const total = _taskCount(t.total), done = _taskCount(t.done);
    const pct = _taskPct(done, total, t.phase);
    let line, cls = '';
    if (t.phase === 'done') {
        line = `Done · ${t.synced || 0} synced` +
            ((t.added || t.removed) ? ` (+${t.added || 0} / −${t.removed || 0})` : '') +
            (t.wishlisted ? `, ${t.wishlisted} wishlisted` : '') +
            (t.failed ? `, ${t.failed} failed` : '');
        cls = 'done';
    } else if (t.phase === 'error') { line = 'Failed: ' + _escToast(t.error || 'error'); cls = 'error'; }
    else line = `${done} / ${total || '…'}` + (t.name ? ' · ' + _escToast(t.name) : '');
    return `
        <div class="${_taskCardClass(cls, pct)}">
            <div class="notif-active-head"><span class="notif-active-title">Syncing collections</span><span class="notif-active-pct">${_taskPctText(pct)}</span></div>
            <div class="notif-active-bar"><div class="notif-active-fill" ${_taskFillStyle(pct)}></div></div>
            <div class="notif-active-sub">${line}</div>
        </div>`;
}

function _overlayActiveHTML() {
    const t = _overlayTask;
    if (!t) return '';
    const total = _taskCount(t.total), done = _taskCount(t.done);
    const pct = _taskPct(done, total, t.phase);
    const verb = t.mode === 'remove' ? 'Removing overlays' : t.mode === 'reset' ? 'Resetting posters' : 'Applying overlays';
    let line, cls = '';
    if (t.phase === 'done') { line = `Done · ${t.applied || 0} updated, ${t.skipped || 0} unchanged` + (t.failed ? `, ${t.failed} failed` : ''); cls = 'done'; }
    else if (t.phase === 'error') { line = 'Failed: ' + _escToast(t.error || 'error'); cls = 'error'; }
    else line = `${done.toLocaleString()} / ${total ? total.toLocaleString() : '…'}` + (t.title ? ' · ' + _escToast(t.title) : '');
    return `
        <div class="${_taskCardClass(cls, pct)}">
            <div class="notif-active-head"><span class="notif-active-title">${verb}</span><span class="notif-active-pct">${_taskPctText(pct)}</span></div>
            <div class="notif-active-bar"><div class="notif-active-fill" ${_taskFillStyle(pct)}></div></div>
            <div class="notif-active-sub">${line}</div>
        </div>`;
}

function _patchOverlayActive() {
    _renderActiveHost();
}

// opts.journal === false skips the server journal: for notes the server
// already logged itself (profile:notify)
// opts.history === false keeps the note out of the panel and the journal
// altogether: a refusal ("isn't part of your profile") or a progress line
// ("Fetching full discography...") is said once, not kept (#2191)
// opts.action = { label, page } or { label, run } gives the note one thing to
// do, on the toast and in the panel
const _TOAST_MAX = 3;                       // more than this and the bell counts, the screen does not fill
const _TOAST_MS = { success: 3800, info: 3800, warning: 6000, error: 8000 };

function showToast(message, type = 'success', helpSection = null, opts = null) {
    const toastKey = `${type}:${message}`;
    const now = Date.now();

    // Deduplication — suppress identical toasts within 5 seconds
    if (_recentToastKeys.has(toastKey) && now - _recentToastKeys.get(toastKey) < 5000) return;
    _recentToastKeys.set(toastKey, now);
    for (const [k, t] of _recentToastKeys) { if (now - t > 10000) _recentToastKeys.delete(k); }

    // Add to notification history. opts.history === false is a toast that
    // passes (a refusal, a progress line): shown, never kept, never journaled
    // (#2191)
    const action = opts && opts.action && opts.action.label ? opts.action : null;
    if (!opts || opts.history !== false) {
        const entry = { id: now + Math.random(), message, type, helpSection, action, timestamp: now, read: false };
        _notifState.history.unshift(entry);
        if (_notifState.history.length > _notifState.maxHistory) _notifState.history.pop();
        _notifState.unreadCount++;
        _updateNotifBadge();
        if (!opts || opts.journal !== false) _queueNotifJournal(type, message);
        // the panel is open: the note joins it, new, without a reopen
        if (_notifState.panelOpen) _renderNotifFeed();
    }

    const container = document.getElementById('toast-container');
    if (!container) return;

    // up to three stand, newest nearest the bell. a fourth takes the oldest's
    // place: the count on the bell is what says there were more
    const standing = Array.from(container.querySelectorAll('.toast-compact:not(.toast-exit)'));
    while (standing.length >= _TOAST_MAX) _dismissToast(standing.shift());

    const kind = _notifIcons[type] ? type : 'info';
    const toast = document.createElement('div');
    toast.className = `toast-compact toast-${kind}`;
    toast.setAttribute('role', kind === 'error' ? 'alert' : 'status');
    toast.innerHTML = `<span class="toast-compact-icon">${_notifIcons[kind]}</span>`
        + `<span class="toast-compact-msg">${_notifMessageHTML(message)}</span>`;

    const addButton = (label, run) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'toast-compact-link';
        btn.textContent = label;
        btn.onclick = (e) => { e.stopPropagation(); run(); _dismissToast(toast); };
        toast.appendChild(btn);
    };
    if (action) addButton(action.label, () => _runNotifAction(action));
    else if (helpSection) addButton('Learn more', () => { if (typeof navigateToDocsSection === 'function') navigateToDocsSection(helpSection); });

    // the line along the bottom is the time left. it stops while you point at it
    const life = (_TOAST_MS[kind] || 3800) + (helpSection || action ? 1500 : 0);
    const timer = document.createElement('span');
    timer.className = 'toast-compact-timer';
    timer.style.animationDuration = life + 'ms';
    toast.appendChild(timer);
    timer.addEventListener('animationend', () => _dismissToast(toast));
    // no animation (reduce motion, max performance): the clock still runs
    toast._fallback = setTimeout(() => _dismissToast(toast), life + 400);
    toast.addEventListener('mouseenter', () => { clearTimeout(toast._fallback); });
    toast.addEventListener('mouseleave', () => {
        clearTimeout(toast._fallback);
        toast._fallback = setTimeout(() => _dismissToast(toast), life);
    });
    toast.onclick = () => _dismissToast(toast);

    container.appendChild(toast);
    requestAnimationFrame(() => toast.classList.add('toast-enter'));
    _notifState.currentToast = toast;
}

function _dismissToast(toast) {
    if (!toast || toast.classList.contains('toast-exit')) return;
    clearTimeout(toast._fallback);
    toast.classList.add('toast-exit');
    setTimeout(() => { toast.remove(); }, 260);
    if (_notifState.currentToast === toast) _notifState.currentToast = null;
}

function _runNotifAction(action) {
    if (!action) return;
    try {
        if (typeof action.run === 'function') action.run();
        else if (action.page && typeof navigateToPage === 'function') navigateToPage(action.page);
    } catch (e) { console.debug('notification action failed', e); }
}

function _escToast(s) { const d = document.createElement('div'); d.textContent = s; return d.innerHTML; }
// `_escAttr` used to be redefined here as a JS-string escaper. Both this file
// and stats-automations.js declared a global `function _escAttr`, and
// stats-automations.js loads SECOND (index.html), so its HTML-entity version
// won for every call site in BOTH files. The onclick builders below therefore
// got &#39; where they needed \' -- the attribute parser decoded it back to a
// bare apostrophe, which terminated the JS string literal and threw a
// SyntaxError that silently killed the whole handler. That is the
// "Road trip-The Rolfe's" delete-button bug, and it was still live
// (frontend-audit FE-07).
//
// There is no second definition now. `_escAttr` (HTML attribute content) and
// `_escJs` (a JS string literal inside an HTML attribute -- the double-decoded
// case) both live in stats-automations.js, and each call site below uses the
// one that matches its context.

function _updateNotifBadge() {
    const badge = document.getElementById('notif-bell-badge');
    if (badge) {
        badge.textContent = _notifState.unreadCount > 99 ? '99+' : _notifState.unreadCount;
        badge.style.display = _notifState.unreadCount > 0 ? '' : 'none';
    }
}

// ── what you have already seen ───────────────────────────────────────────────
// Opening the panel used to mark everything read on the spot, so the panel
// could never show you which notes were new. And the list lived in memory, so
// a reload emptied it while the server's journal sat right there. Now: notes
// stay "new" until the panel closes, the moment it closes is remembered in
// this browser, and a fresh page fills the panel from the journal.
const _NOTIF_SEEN_KEY = 'ss.notif.seenAt';

function _notifSeenAt() {
    try { return Number(window.localStorage.getItem(_NOTIF_SEEN_KEY)) || 0; } catch (e) { return 0; }
}

function _notifMarkSeen() {
    _notifState.history.forEach(e => { e.read = true; });
    _notifState.unreadCount = 0;
    _updateNotifBadge();
    try { window.localStorage.setItem(_NOTIF_SEEN_KEY, String(Date.now())); } catch (e) { /* private window */ }
}

// the journal stamps in UTC ("2026-11-12 22:14:03"); a browser reads that as local
function _notifStampMs(created) {
    const text = String(created || '');
    const ms = Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(text) ? text : text.replace(' ', 'T') + 'Z');
    return Number.isFinite(ms) ? ms : Date.now();
}

function _seedNotifPanelFromJournal() {
    if (_notifState.seeded) return;
    _notifState.seeded = true;
    fetch('/api/notifications/history?limit=' + _notifState.maxHistory)
        .then(r => (r.ok ? r.json() : null))
        .then(data => {
            const rows = (data && data.notifications) || [];
            if (!rows.length) return;
            const seenAt = _notifSeenAt();
            let clearedAt = 0;
            try { clearedAt = Number(window.localStorage.getItem('ss.notif.clearedAt')) || 0; } catch (e) { clearedAt = 0; }
            // anything this page already showed is in the list; the journal's copy of it is not a second note
            const have = new Set(_notifState.history.map(e => e.type + '|' + e.message));
            const older = [];
            rows.forEach(row => {
                const key = row.type + '|' + row.message;
                const stamp = _notifStampMs(row.created_at);
                if (stamp <= clearedAt) return;
                if (have.has(key) && Date.now() - stamp < 120000) return;
                older.push({ id: 'j' + row.id, message: row.message, type: row.type, helpSection: null,
                    action: null, timestamp: stamp, read: stamp <= seenAt });
            });
            if (!older.length) return;
            _notifState.history = _notifState.history.concat(older)
                .sort((a, b) => b.timestamp - a.timestamp).slice(0, _notifState.maxHistory);
            _notifState.unreadCount = _notifState.history.filter(e => !e.read).length;
            _updateNotifBadge();
            if (_notifState.panelOpen) _renderNotifFeed();
        })
        .catch(() => { /* the panel starts empty, as it always did */ });
}
setTimeout(_seedNotifPanelFromJournal, 1800);

// ── system health, as symbols in the panel header ────────────────────────────
// Health is a STATE, not an event: "slskd is unreachable" stays true until it is
// fixed. So it does not belong in the notification history, where reading an
// entry marks it done and a dismissed warning is a warning you no longer have.
// It lives in the header of that panel instead — always visible while the panel
// is open, costing one line, with the detail a click away.
let _notifHealth = null;

function _notifHealthHTML() {
    if (!_notifHealth || !_notifViewerIsAdmin()) return '';
    const checks = _notifHealth.checks || [];
    if (!checks.length) return '';
    const n = s => checks.filter(c => c.status === s).length;
    const bits = [];
    // Only non-zero counts get a symbol: a "0 problems" badge is noise. Each is
    // a dot, a count and a word, so the pill reads without a legend.
    if (n('error')) bits.push(`<span class="notif-health-sym notif-health-sym--error"><i></i>${n('error')} down</span>`);
    if (n('warning')) bits.push(`<span class="notif-health-sym notif-health-sym--warn"><i></i>${n('warning')} warning${n('warning') === 1 ? '' : 's'}</span>`);
    if (n('ok')) bits.push(`<span class="notif-health-sym notif-health-sym--ok"><i></i>${n('ok')} ok</span>`);
    const worst = n('error') ? 'error' : n('warning') ? 'warning' : 'ok';
    return `<button class="notif-health-btn notif-health-btn--${worst}" type="button"
                onclick="_openHealthModal()" title="System health — click for detail">${bits.join('')}</button>`;
}

function _seedNotifHealth() {
    if (!_notifViewerIsAdmin()) return Promise.resolve();
    return fetch('/api/video/health', { headers: { Accept: 'application/json' } })
        .then(r => (r.ok ? r.json() : null))
        .then(h => {
            _notifHealth = h;
            const host = document.querySelector('[data-notif-health]');
            if (host) host.innerHTML = _notifHealthHTML();
        })
        .catch(() => { /* the panel is useful without it */ });
}

function _closeHealthModal() {
    const ov = document.getElementById('notif-health-overlay');
    if (ov) { ov.classList.remove('visible'); setTimeout(() => ov.remove(), 200); }
}

function _healthRowsHTML() {
    const checks = (_notifHealth && _notifHealth.checks) || [];
    if (!checks.length) return '<div class="notif-panel-empty">Nothing to report.</div>';
    const esc = s => String(s == null ? '' : s)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    // the worst first: what needs you is not under a row of things that are fine
    const rank = { error: 0, warning: 1, ok: 2 };
    const sorted = checks.slice().sort((a, b) => (rank[a.status] ?? 3) - (rank[b.status] ?? 3));
    return sorted.map(c => {
        // a healthy check reports its facts as "name: value; name: value". those
        // read better as labels than as one long sentence. anything that needs
        // attention keeps its whole sentence, word for word.
        const parts = String(c.detail == null ? '' : c.detail).split(/;\s+/).map(p => p.trim()).filter(Boolean);
        const facts = c.status === 'ok' && parts.length >= 2 && parts.every(p => /^[^:]{1,40}:\s*\S/.test(p) || /\s/.test(p));
        const detail = facts
            ? `<div class="notif-health-facts">${parts.map(p => {
                const cut = p.indexOf(':');
                return cut > 0
                    ? `<span>${esc(p.slice(0, cut))} <b>${esc(p.slice(cut + 1).trim())}</b></span>`
                    : `<span><b>${esc(p)}</b></span>`;
            }).join('')}</div>`
            : `<div class="notif-health-detail">${esc(c.detail)}</div>`;
        return `
        <div class="notif-health-row notif-health-row--${esc(c.status)}">
            <span class="notif-health-ico" aria-hidden="true"></span>
            <div class="notif-health-text">
                <div class="notif-health-label">${esc(c.label)}</div>
                ${detail}
            </div>
        </div>`;
    }).join('');
}

function _openHealthModal() {
    _closeNotifPanel();
    _closeHealthModal();
    const overlay = document.createElement('div');
    overlay.id = 'notif-health-overlay';
    overlay.className = 'notif-history-overlay';
    overlay.innerHTML = `
        <div class="notif-history-modal notif-history-modal--health" role="dialog" aria-modal="true" aria-label="System health" tabindex="-1">
            <div class="notif-history-header">
                <span class="notif-history-title">System health</span>
                <span class="notif-health" data-notif-health-summary></span>
                <button class="notif-icon-btn notif-history-close" type="button" onclick="_closeHealthModal()" title="Close" aria-label="Close">${_notifGlyphs.close}</button>
            </div>
            <div class="notif-history-body" data-notif-health-body>${_healthRowsHTML()}</div>
        </div>`;
    overlay.addEventListener('click', e => { if (e.target === overlay) _closeHealthModal(); });
    overlay.addEventListener('keydown', e => { if (e.key === 'Escape') _closeHealthModal(); });
    document.body.appendChild(overlay);
    requestAnimationFrame(() => {
        overlay.classList.add('visible');
        const modal = overlay.querySelector('.notif-history-modal');
        if (modal) modal.focus();
    });
    // Re-read on open: the panel may have been sitting there a while, and stale
    // health is the one thing this modal must not show.
    return _seedNotifHealth().then(() => {
        const body = overlay.querySelector('[data-notif-health-body]');
        if (body) body.innerHTML = _healthRowsHTML();
    });
}

function toggleNotifPanel() {
    if (_notifState.panelOpen) {
        _closeNotifPanel();
    } else {
        _openNotifPanel();
    }
}

// ── running now ──────────────────────────────────────────────────────────────
// Every long job pins a row here. Three show; the rest fold under one line, so
// a busy night does not push the notes off the panel.
const _NOTIF_JOBS_SHOWN = 3;

// what Running now asks the server for. a member asks for their own things
// only: the server's jobs answer an admin alone (#2170)
function _seedNotifTasks() {
    _seedMusicAutomationTask();
    _seedMusicDownloadTask();
    _seedLastfmImportTask();
    _seedListenbrainzImportTask();
    if (!_notifViewerIsAdmin()) return;
    _seedOverlayTask();
    _seedCollectionSyncTask();
    _seedCollectionArtTask();
    _seedVideoBulkTask();
    _seedMusicRepairTask();
    _seedMusicMediaScanTask();
}

function _renderActiveHost() {
    const host = document.querySelector('#notif-panel [data-notif-active-host]');
    if (!host) return;
    const cards = _musicActiveHTML() + (_notifViewerIsAdmin()
        ? _overlayActiveHTML() + _colSyncActiveHTML() + _colArtActiveHTML() + _videoBulkActiveHTML()
        : '');
    const scratch = document.createElement('div');
    scratch.innerHTML = cards;
    const jobs = Array.from(scratch.children);
    if (!jobs.length) { host.innerHTML = ''; return; }
    const open = !!_notifState.jobsOpen;
    const extra = Math.max(0, jobs.length - _NOTIF_JOBS_SHOWN);
    jobs.forEach((job, i) => { if (!open && i >= _NOTIF_JOBS_SHOWN) job.classList.add('notif-active--folded'); });
    host.innerHTML = `<div class="notif-section"><span>Running now</span><b>${jobs.length} ${jobs.length === 1 ? 'job' : 'jobs'}</b></div>`
        + jobs.map(j => j.outerHTML).join('')
        + (extra ? `<button type="button" class="notif-active-more" onclick="_toggleNotifJobs()">${open ? 'Show fewer' : `and ${extra} more running`}</button>` : '');
}

// ── working in the background ────────────────────────────────────────────────
// the live strip: music, video and enrichment, each with what it is on right
// now, how far along, and why it waits when it does (api/background_work.py).
// the work steps aside for streams by itself; this only shows it.
// an ask that hasn't answered in this long is dropped, so a hung one never
// freezes the strip; after this many misses in a row (or a frame this old)
// the strip says it isn't updating instead of passing old numbers off as live
const _NOTIF_LIVE_TIMEOUT_MS = 9000;
const _NOTIF_LIVE_STALE_MISSES = 3;
const _NOTIF_LIVE_STALE_MS = 30000;

function _seedNotifLive() {
    if (!_notifViewerIsAdmin()) return;
    _notifState.liveOpenedAt = Date.now();
    // the bell opens on what the strip last showed (or a "checking" line on
    // the first open), never on nothing, then the fresh answer replaces it
    if (_notifState.liveLast) _renderNotifLive(_notifState.liveLast, _notifLiveIsStale());
    else _renderNotifLiveChecking();
    const gen = _notifState.liveGen;
    const load = () => {
        if (!document.querySelector('#notif-panel [data-notif-live-host]')) return;
        // a profile switch while open: a member never asks
        if (!_notifViewerIsAdmin() || gen !== _notifState.liveGen) return;
        // one ask at a time: a slow answer never stacks more behind it
        if (_notifState.liveInFlight) return;
        _notifState.liveInFlight = true;
        const ask = ++_notifState.liveAsk;
        const ctrl = typeof AbortController === 'function' ? new AbortController() : null;
        const timer = ctrl ? setTimeout(() => ctrl.abort(), _NOTIF_LIVE_TIMEOUT_MS) : null;
        const missed = () => {
            if (gen !== _notifState.liveGen) return;
            _notifState.liveMisses += 1;
            if (_notifState.liveLast) _renderNotifLive(_notifState.liveLast, _notifLiveIsStale());
            else _renderNotifLive({ lanes: [] });
        };
        fetch('/api/background-work/live', ctrl ? { signal: ctrl.signal } : undefined)
            .then(r => (r.ok ? r.json() : null))
            .then(data => {
                // a pause or resume, or a profile switch, since this was asked:
                // its answer is from before, the next one is the truth
                if (gen !== _notifState.liveGen) return;
                if (data && data.success) {
                    _notifState.liveLast = data;
                    _notifState.liveAt = Date.now();
                    _notifState.liveMisses = 0;
                    _renderNotifLive(data, false);
                } else {
                    missed();
                }
            })
            .catch(missed)
            .finally(() => {
                if (timer !== null) clearTimeout(timer);
                if (ask === _notifState.liveAsk) _notifState.liveInFlight = false;
            });
    };
    load();
    if (_notifState.liveTimer) clearInterval(_notifState.liveTimer);
    _notifState.liveTimer = setInterval(load, 3000);
}

function _notifLiveIsStale() {
    if (!_notifState.liveLast) return false;
    // only time with the bell open counts: a frame from before a closed spell
    // isn't "not updating" the moment the bell opens again
    const since = Math.max(_notifState.liveAt || 0, _notifState.liveOpenedAt || 0);
    return _notifState.liveMisses >= _NOTIF_LIVE_STALE_MISSES
        || Date.now() - since > _NOTIF_LIVE_STALE_MS;
}

// a new start for the strip: answers asked before this are dropped
function _notifLiveRestart() {
    _notifState.liveGen += 1;
    _notifState.liveInFlight = false;
    if (_notifState.liveTimer) { clearInterval(_notifState.liveTimer); _notifState.liveTimer = null; }
}

function _renderNotifLiveChecking() {
    const host = document.querySelector('#notif-panel [data-notif-live-host]');
    if (!host) return;
    host.innerHTML = '<div class="notif-section"><span>Working in the background</span></div>'
        + '<div class="notif-live" aria-busy="true"><div class="notif-live-main">'
        + '<div class="notif-live-sub">Checking what\'s running…</div></div></div>';
}

function _notifLiveCount(n) {
    return Number(n || 0).toLocaleString();
}

function _notifLiveEta(s) {
    if (!s || s < 60) return '';
    if (s < 3600) return `about ${Math.round(s / 60)} min left`;
    if (s < 86400 * 2) return `about ${Math.round(s / 3600)} h left`;
    return `about ${Math.round(s / 86400)} days left`;
}

const _NOTIF_LIVE_STATE = { working: 'Working', waiting: 'Waiting', paused: 'Paused' };
// a lane with no artwork for what it is on wears its own mark
const _NOTIF_LIVE_ICON = {
    music: '<svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor"><path d="M9 17.5a2.5 2.5 0 1 1-2.5-2.5c.53 0 1 .16 1.5.43V5l11-2v11.5a2.5 2.5 0 1 1-2.5-2.5c.53 0 1 .16 1.5.43V7.3L9 8.9z"/></svg>',
    video: '<svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor"><path d="M4 5h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1zm1 2v2h2V7zm0 4v2h2v-2zm0 4v2h2v-2zm12-8v2h2V7zm0 4v2h2v-2zm0 4v2h2v-2zM9 7v10h6V7z"/></svg>',
    enrichment: '<svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor"><path d="M12 2l1.8 5.2L19 9l-5.2 1.8L12 16l-1.8-5.2L5 9l5.2-1.8zm6 11l.9 2.6 2.6.9-2.6.9L18 20l-.9-2.6-2.6-.9 2.6-.9zM6 15l.7 1.8 1.8.7-1.8.7L6 20l-.7-1.8-1.8-.7 1.8-.7z"/></svg>',
};

function _notifLiveLaneHTML(lane) {
    const job = lane.lead;
    if (!job) return '';
    const item = job.item || {};
    const art = item.art
        ? `<img class="notif-live-art" src="${_escToast(item.art)}" alt="" loading="lazy" onerror="this.remove()">`
        : `<span class="notif-live-art notif-live-art--icon" aria-hidden="true">${_NOTIF_LIVE_ICON[lane.key] || ''}</span>`;
    const pct = job.total ? Math.max(0, Math.min(100, Math.round(((job.done || 0) / job.total) * 100))) : null;
    const counts = job.total
        ? `${_notifLiveCount(job.done)} of ${_notifLiveCount(job.total)}`
        : (job.done ? `${_notifLiveCount(job.done)} done` : '');
    const eta = job.state === 'working' ? _notifLiveEta(job.eta_s) : '';
    const what = job.state === 'working' && item.title
        ? `<div class="notif-live-title">${_escToast(item.title)}</div>`
          + (item.subtitle ? `<div class="notif-live-sub">${_escToast(item.subtitle)}</div>` : '')
        : `<div class="notif-live-title">${_escToast(job.label)}</div>`
          + (job.why ? `<div class="notif-live-sub notif-live-why">${_escToast(job.why[0].toUpperCase() + job.why.slice(1))}</div>` : '');
    const others = (lane.jobs || []).filter(j => j !== job && j.key !== job.key && j.state !== 'idle' && j.state !== 'off');
    const more = others.length
        ? `<div class="notif-live-more">${others.slice(0, 3).map(j => `<span data-state="${j.state}">${_escToast(j.label)}</span>`).join('')}</div>`
        : '';
    const canPause = lane.key === 'music' || lane.key === 'video';
    const paused = job.state === 'paused';
    const ctl = canPause
        ? `<button type="button" class="notif-icon-btn notif-live-ctl" onclick="_notifLiveControl('${lane.key}', '${paused ? 'resume' : 'pause'}')"
              title="${paused ? 'Resume' : 'Pause'} ${_escToast(lane.title.toLowerCase())} work" aria-label="${paused ? 'Resume' : 'Pause'} ${_escToast(lane.title.toLowerCase())} work">${paused ? '▶' : '❚❚'}</button>`
        : '';
    return `<div class="notif-live" data-state="${job.state}" data-lane="${lane.key}">
        ${art}
        <div class="notif-live-main">
            <div class="notif-live-head"><span class="notif-live-dot" aria-hidden="true"></span>
                <span class="notif-live-lane">${_escToast(lane.title)}</span>
                <span class="notif-live-state">${_NOTIF_LIVE_STATE[job.state] || ''}${job.state === 'working' && job.verb ? ` · ${_escToast(job.verb.toLowerCase())}` : ''}</span></div>
            ${what}
            ${pct !== null ? `<div class="notif-active-bar"><div class="notif-active-fill" style="width:${pct}%"></div></div>` : ''}
            ${counts || eta ? `<div class="notif-live-meta">${[counts, eta].filter(Boolean).join(' · ')}</div>` : ''}
            ${more}
        </div>
        ${ctl}
    </div>`;
}

function _renderNotifLive(data, stale = false) {
    const host = document.querySelector('#notif-panel [data-notif-live-host]');
    if (!host) return;
    // at most the three lanes, and only the ones with something going on
    const lanes = (data.lanes || []).filter(l => l.active).slice(0, 3);
    if (!lanes.length) { host.innerHTML = ''; return; }
    const p = data.pressure || {};
    // the server hasn't answered for a while: say so, quietly, where the cpu goes
    const machine = stale
        ? '<b title="The server hasn\'t answered for a while: this is the last it said">not updating</b>'
        : typeof p.foreground_cpu === 'number'
            ? `<b title="What the server is using for everything but this work">CPU ${Math.round(p.foreground_cpu)}%</b>` : '';
    host.innerHTML = `<div class="notif-section"><span>Working in the background</span>${machine}</div>`
        + lanes.map(_notifLiveLaneHTML).join('');
}

function _notifLiveControl(lane, action) {
    // an ask out from before the click would answer with the old state and
    // flip the button back: drop it, start over once the server has it
    _notifLiveRestart();
    const reseed = () => { if (_notifState.panelOpen) _seedNotifLive(); };
    const refused = () => {
        reseed();
        if (typeof showToast === 'function') showToast("Couldn't change it", 'error');
    };
    fetch(`/api/background-work/${lane}/${action}`, { method: 'POST' })
        .then(r => (r.ok ? r.json() : null))
        .then(body => {
            if (!body || !body.success) { refused(); return; }
            // the last frame shows the lane as it is now, until the server's next word
            const last = _notifState.liveLast;
            const l = last && (last.lanes || []).find(x => x.key === lane);
            if (l && l.lead) l.lead = { ...l.lead, state: action === 'pause' ? 'paused' : 'working' };
            reseed();
        })
        .catch(refused);
}

function _toggleNotifJobs() {
    _notifState.jobsOpen = !_notifState.jobsOpen;
    _renderActiveHost();
}

function _openNotifPanel() {
    // an old panel still fading out is removed now, not left to stack
    const stale = document.getElementById('notif-panel');
    if (stale) stale.remove();

    _notifState.panelOpen = true;
    // the bell stops counting, the notes stay marked new until you close
    const badge = document.getElementById('notif-bell-badge');
    if (badge) badge.style.display = 'none';

    const btn = document.getElementById('notif-bell-btn');
    if (btn) btn.setAttribute('aria-expanded', 'true');
    const panel = document.createElement('div');
    panel.id = 'notif-panel';
    panel.className = 'notif-panel';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', 'Notifications');
    panel.tabIndex = -1;

    panel.innerHTML = `
        <div class="notif-panel-header">
            <span class="notif-panel-title">Notifications</span>
            <span class="notif-health" data-notif-health>${_notifHealthHTML()}</span>
            <button class="notif-icon-btn" type="button" onclick="_openNotifHistory()" title="History" aria-label="History">${_notifGlyphs.history}</button>
            <button class="notif-icon-btn" type="button" data-notif-clear onclick="_clearNotifHistory()" title="Clear this list" aria-label="Clear this list">${_notifGlyphs.clear}</button>
        </div>
        <div class="notif-filter-row" role="group" aria-label="Filter notifications"></div>
        <div class="notif-live-host" data-notif-live-host></div>
        <div class="notif-active-host" data-notif-active-host></div>
        <div class="notif-panel-body"></div>
        <div class="notif-panel-sys" data-notif-sys>${_notifSysHTML()}</div>
    `;

    document.body.appendChild(panel);
    _renderActiveHost();
    _renderNotifFeed();
    // the background work first: the browser holds ~6 asks per server at
    // once, and this one sat at the back of the queue behind every seed
    _seedNotifLive();     // the background work right now (admins), every few seconds while open
    _seedNotifTasks();    // refresh the Active cards from the server on open (socket keeps them live after)
    _seedNotifHealth();   // system health symbols (see _notifHealthHTML)
    _seedNotifSys();      // fresh system numbers even when the socket is down

    // Position above the bell button
    if (btn) {
        const rect = btn.getBoundingClientRect();
        panel.style.right = (window.innerWidth - rect.right) + 'px';
        panel.style.bottom = (window.innerHeight - rect.top + 8) + 'px';
        // the room above the bell, so a tall tray never runs off the top
        panel.style.maxHeight = Math.max(320, Math.min(820, rect.top - 24)) + 'px';
    }

    requestAnimationFrame(() => { panel.classList.add('visible'); panel.focus({ preventScroll: true }); });

    panel.addEventListener('keydown', e => {
        if (e.key === 'Escape') { e.stopPropagation(); _closeNotifPanel(); if (btn) btn.focus(); }
    });
    // the relative times ("40s ago") move while the panel is open
    _notifState.clockTimer = setInterval(() => {
        document.querySelectorAll('#notif-panel [data-notif-at]').forEach(el => {
            el.textContent = _notifTimeAgo(Number(el.getAttribute('data-notif-at')));
        });
    }, 15000);

    // Close on outside click
    setTimeout(() => {
        const closeHandler = e => {
            if (!panel.isConnected) { document.removeEventListener('click', closeHandler); return; }
            // a row that was just removed (dismiss, show more) is no longer inside the panel
            if (!e.target.isConnected) return;
            if (!panel.contains(e.target) && !(e.target.closest && e.target.closest('#notif-bell-btn'))) {
                _closeNotifPanel();
                document.removeEventListener('click', closeHandler);
            }
        };
        document.addEventListener('click', closeHandler);
    }, 100);
}

function _closeNotifPanel() {
    const wasOpen = _notifState.panelOpen;
    _notifState.panelOpen = false;
    if (_notifState.clockTimer) { clearInterval(_notifState.clockTimer); _notifState.clockTimer = null; }
    if (_notifState.liveTimer) { clearInterval(_notifState.liveTimer); _notifState.liveTimer = null; }
    const btn = document.getElementById('notif-bell-btn');
    if (btn) btn.setAttribute('aria-expanded', 'false');
    // closing is what reads them: you have had your look
    if (wasOpen) _notifMarkSeen();
    const panel = document.getElementById('notif-panel');
    if (panel) {
        panel.classList.remove('visible');
        setTimeout(() => panel.remove(), 200);
    }
}

function _clearNotifHistory() {
    // Panel-only: the server journal keeps everything (see History).
    _notifState.history = [];
    _notifState.unreadCount = 0;
    _updateNotifBadge();
    // remembered, so a reload does not bring the cleared notes back from the journal
    try { window.localStorage.setItem('ss.notif.clearedAt', String(Date.now())); } catch (e) { /* private window */ }
    _closeNotifPanel();
}

// ── panel filter (Kazimir: "is there a place to filter notifications?") ─────
// named, with how many of each: four bare symbols said nothing about what was there
const _NOTIF_FILTERS = [
    ['all', 'All'], ['error', 'Problems'], ['warning', 'Warnings'], ['success', 'Done'], ['info', 'Info'],
];

function _notifFilterChipsHTML() {
    const counts = { all: _notifState.history.length };
    _notifState.history.forEach(e => { counts[e.type] = (counts[e.type] || 0) + 1; });
    return _NOTIF_FILTERS.map(([key, label]) => {
        const n = counts[key] || 0;
        // a kind with nothing in it is not a filter worth offering
        if (key !== 'all' && !n && _notifState.filter !== key) return '';
        return `<button type="button" class="notif-filter-chip${_notifState.filter === key ? ' active' : ''}"
                 aria-pressed="${_notifState.filter === key}"
                 onclick="_setNotifFilter('${key}')">${label}<b>${n}</b></button>`;
    }).join('');
}

function _notifDayStart(ts) {
    const d = new Date(ts); d.setHours(0, 0, 0, 0); return d.getTime();
}

// "New", then the days behind it
function _notifSectionOf(entry, today) {
    if (!entry.read) return 'New';
    const day = _notifDayStart(entry.timestamp);
    if (day >= today) return 'Earlier today';
    if (day >= today - 86400000) return 'Yesterday';
    return 'Older';
}

function _notifEntryHTML(entry, more) {
    const kind = _notifIcons[entry.type] ? entry.type : 'info';
    const found = _notifPathOf(entry.message);
    const links = [];
    if (entry.action) links.push(`<button type="button" class="notif-entry-link" onclick="_notifEntryAction('${entry.id}')">${_escToast(entry.action.label)}</button>`);
    if (entry.helpSection) links.push(`<button type="button" class="notif-entry-link" onclick="_notifEntryHelp('${entry.id}')">Learn more</button>`);
    if (found) links.push(`<button type="button" class="notif-entry-link" onclick="_notifEntryCopy('${entry.id}', this)">Copy path</button>`);
    if (more > 0) links.push(`<button type="button" class="notif-entry-more" onclick="_notifExpandFamily('${entry.id}')">and ${more} more like this</button>`);
    return `
            <div class="notif-entry notif-entry-${kind}${entry.read ? '' : ' notif-entry--new'}" data-notif-id="${entry.id}">
                <span class="notif-entry-icon notif-icon-${kind}" title="${_NOTIF_KIND_LABEL[kind]}">${_notifIcons[kind]}</span>
                <div class="notif-entry-body">
                    <div class="notif-entry-msg">${_notifMessageHTML(entry.message)}</div>
                    ${found ? `<div class="notif-entry-path" title="${_escAttr(found.path)}"><bdi>${_escToast(found.path)}</bdi></div>` : ''}
                    ${links.length ? `<div class="notif-entry-meta">${links.join('')}</div>` : ''}
                </div>
                <span class="notif-entry-when" data-notif-at="${entry.timestamp}">${_notifTimeAgo(entry.timestamp)}</span>
                <button type="button" class="notif-entry-x" title="Dismiss" aria-label="Dismiss" onclick="_dismissNotifEntry('${entry.id}')">${_notifGlyphs.close}</button>
            </div>`;
}

function _notifEntriesHTML() {
    const entries = _notifState.filter === 'all'
        ? _notifState.history
        : _notifState.history.filter(e => e.type === _notifState.filter);
    if (entries.length === 0) {
        return _notifState.filter === 'all'
            ? (_notifViewerIsAdmin()
                ? '<div class="notif-panel-empty"><b>You are all caught up</b>Downloads, scans and jobs leave their notes here.</div>'
                : '<div class="notif-panel-empty"><b>You are all caught up</b>Your downloads and requests leave their notes here.</div>')
            : '<div class="notif-panel-empty"><b>Nothing with this filter</b>Pick All to see every note.</div>';
    }
    const today = _notifDayStart(Date.now());
    const open = _notifState.openFamilies || (_notifState.openFamilies = {});
    let html = '', section = null, i = 0;
    while (i < entries.length) {
        const entry = entries[i];
        const name = _notifSectionOf(entry, today);
        if (name !== section) {
            section = name;
            const count = entries.filter(e => _notifSectionOf(e, today) === name).length;
            html += `<div class="notif-section"><span>${name}</span>${name === 'New' ? `<b>${count}</b>` : ''}</div>`;
        }
        // the notes right behind this one that say the same thing about something else
        const family = _notifFamily(entry);
        let j = i + 1;
        while (j < entries.length && _notifFamily(entries[j]) === family
            && _notifSectionOf(entries[j], today) === name) j++;
        const run = entries.slice(i, j);
        if (run.length >= 3 && !open[family + '|' + name]) {
            html += _notifEntryHTML(entry, run.length - 1);
        } else {
            html += run.map(e => _notifEntryHTML(e, 0)).join('');
        }
        i = j;
    }
    return html;
}

function _renderNotifFeed() {
    const panel = document.getElementById('notif-panel');
    if (!panel) return;
    const row = panel.querySelector('.notif-filter-row');
    const body = panel.querySelector('.notif-panel-body');
    const clear = panel.querySelector('[data-notif-clear]');
    if (row) row.innerHTML = _notifFilterChipsHTML();
    if (body) body.innerHTML = _notifEntriesHTML();
    if (clear) clear.hidden = _notifState.history.length === 0;
}

function _setNotifFilter(key) {
    _notifState.filter = key;
    _renderNotifFeed();
}

function _notifEntryById(id) {
    return _notifState.history.find(e => String(e.id) === String(id)) || null;
}

function _dismissNotifEntry(id) {
    const entry = _notifEntryById(id);
    if (!entry) return;
    _notifState.history = _notifState.history.filter(e => e !== entry);
    if (!entry.read) _notifState.unreadCount = Math.max(0, _notifState.unreadCount - 1);
    const el = document.querySelector(`#notif-panel [data-notif-id="${CSS.escape(String(id))}"]`);
    if (el) {
        el.classList.add('notif-entry--leaving');
        setTimeout(_renderNotifFeed, 180);
    } else {
        _renderNotifFeed();
    }
}

function _notifExpandFamily(id) {
    const entry = _notifEntryById(id);
    if (!entry) return;
    const open = _notifState.openFamilies || (_notifState.openFamilies = {});
    open[_notifFamily(entry) + '|' + _notifSectionOf(entry, _notifDayStart(Date.now()))] = true;
    _renderNotifFeed();
}

function _notifEntryAction(id) {
    const entry = _notifEntryById(id);
    if (!entry || !entry.action) return;
    _closeNotifPanel();
    _runNotifAction(entry.action);
}

function _notifEntryHelp(id) {
    const entry = _notifEntryById(id);
    if (!entry || !entry.helpSection) return;
    _closeNotifPanel();
    if (typeof navigateToDocsSection === 'function') navigateToDocsSection(entry.helpSection);
}

function _notifEntryCopy(id, button) {
    const entry = _notifEntryById(id);
    const found = entry && _notifPathOf(entry.message);
    if (!found) return;
    _notifCopy(found.path, ok => {
        if (!button) return;
        button.textContent = ok ? 'Copied' : 'Could not copy';
        setTimeout(() => { if (button.isConnected) button.textContent = 'Copy path'; }, 1600);
    });
}

// ── persistent history modal (server journal; survives Clear All) ───────────
const _notifHistState = { type: '', q: '', offset: 0, pageSize: 100, total: 0, lastDay: null };

function _notifHistChipsHTML(counts) {
    const c = counts || {};
    const all = (c.success || 0) + (c.error || 0) + (c.warning || 0) + (c.info || 0);
    return _NOTIF_FILTERS.map(([key, label]) => {
        const value = key === 'all' ? '' : key;
        const n = key === 'all' ? all : (c[key] || 0);
        return `<button type="button" class="notif-filter-chip${_notifHistState.type === value ? ' active' : ''}"
                 aria-pressed="${_notifHistState.type === value}"
                 onclick="_notifHistFilterChanged('${value}')">${label}<b>${n.toLocaleString()}</b></button>`;
    }).join('');
}

function _openNotifHistory() {
    _closeNotifPanel();
    _closeNotifHistory();
    const overlay = document.createElement('div');
    overlay.id = 'notif-history-overlay';
    overlay.className = 'notif-history-overlay visible';
    overlay.innerHTML = `
        <div class="notif-history-modal" role="dialog" aria-modal="true" aria-label="Notification history" tabindex="-1">
            <div class="notif-history-header">
                <span class="notif-history-title">History</span>
                <button class="notif-icon-btn" type="button" onclick="_clearServerNotifHistory()" title="Clear history" aria-label="Clear history">${_notifGlyphs.clear}</button>
                <button class="notif-icon-btn notif-history-close" type="button" onclick="_closeNotifHistory()" title="Close" aria-label="Close">${_notifGlyphs.close}</button>
            </div>
            <div class="notif-history-controls">
                <label class="notif-history-searchbox">${_notifGlyphs.search}
                    <input class="notif-history-search" type="search" placeholder="Search messages" aria-label="Search messages"
                           oninput="_notifHistSearchChanged(this.value)">
                </label>
            </div>
            <div class="notif-filter-row" data-notif-history-chips role="group" aria-label="Filter history">${_notifHistChipsHTML(null)}</div>
            <div class="notif-history-body" data-notif-history-list>
                <div class="notif-panel-empty">Loading…</div>
            </div>
            <div class="notif-history-footer">
                <span data-notif-history-count></span>
                <button class="notif-history-more hidden" type="button" data-notif-history-more
                        onclick="_loadNotifHistory(false)">Load more</button>
            </div>
        </div>`;
    overlay.addEventListener('click', e => { if (e.target === overlay) _closeNotifHistory(); });
    overlay.addEventListener('keydown', e => { if (e.key === 'Escape') _closeNotifHistory(); });
    document.body.appendChild(overlay);
    const search = overlay.querySelector('.notif-history-search');
    if (search) search.focus();
    _notifHistState.type = '';
    _notifHistState.q = '';
    _loadNotifHistory(true);
}

function _closeNotifHistory() {
    const el = document.getElementById('notif-history-overlay');
    if (el) el.remove();
}

let _notifHistSearchTimer = null;
function _notifHistSearchChanged(value) {
    _notifHistState.q = value.trim();
    clearTimeout(_notifHistSearchTimer);
    _notifHistSearchTimer = setTimeout(() => _loadNotifHistory(true), 300);
}

function _notifHistFilterChanged(value) {
    _notifHistState.type = value || '';
    _loadNotifHistory(true);
}

function _notifDayLabel(ts) {
    const today = _notifDayStart(Date.now());
    const day = _notifDayStart(ts);
    if (day === today) return 'Today';
    if (day === today - 86400000) return 'Yesterday';
    return new Date(ts).toLocaleDateString(undefined, { weekday: 'long', month: 'short', day: 'numeric' });
}

function _notifClock(ts) {
    return new Date(ts).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

async function _loadNotifHistory(reset) {
    const list = document.querySelector('[data-notif-history-list]');
    const more = document.querySelector('[data-notif-history-more]');
    const chips = document.querySelector('[data-notif-history-chips]');
    const count = document.querySelector('[data-notif-history-count]');
    if (!list) return;
    if (reset) { _notifHistState.offset = 0; _notifHistState.lastDay = null; }
    const params = new URLSearchParams({
        limit: String(_notifHistState.pageSize),
        offset: String(_notifHistState.offset),
    });
    if (_notifHistState.type) params.set('type', _notifHistState.type);
    if (_notifHistState.q) params.set('q', _notifHistState.q);
    try {
        const res = await fetch('/api/notifications/history?' + params.toString());
        const data = res.ok ? await res.json() : null;
        const rows = (data && data.notifications) || [];
        let html = '';
        rows.forEach(r => {
            const kind = _notifIcons[r.type] ? r.type : 'info';
            const at = _notifStampMs(r.created_at);
            const day = _notifDayLabel(at);
            // a new day is a heading, once
            if (day !== _notifHistState.lastDay) {
                _notifHistState.lastDay = day;
                html += `<div class="notif-section"><span>${_escToast(day)}</span></div>`;
            }
            html += `
                <div class="notif-entry notif-entry-${kind}">
                    <span class="notif-entry-icon notif-icon-${kind}" title="${_NOTIF_KIND_LABEL[kind]}">${_notifIcons[kind]}</span>
                    <div class="notif-entry-body">
                        <div class="notif-entry-msg">${_notifMessageHTML(r.message)}</div>
                    </div>
                    <span class="notif-entry-when" title="${_escAttr(new Date(at).toLocaleString())}">${_notifClock(at)}</span>
                </div>`;
        });
        if (reset) {
            list.innerHTML = html || `<div class="notif-panel-empty"><b>Nothing here</b>${_notifHistState.q || _notifHistState.type ? 'No note matches that search.' : 'Notes are kept here after they leave the bell.'}</div>`;
        } else if (html) {
            list.insertAdjacentHTML('beforeend', html);
        }
        _notifHistState.offset += rows.length;
        if (data && data.counts && chips) chips.innerHTML = _notifHistChipsHTML(data.counts);
        const total = data && Number.isFinite(Number(data.total)) ? Number(data.total) : null;
        if (count) {
            count.textContent = total == null || !_notifHistState.offset ? ''
                : `Showing ${_notifHistState.offset.toLocaleString()} of ${total.toLocaleString()}`;
        }
        const done = total != null ? _notifHistState.offset >= total : rows.length < _notifHistState.pageSize;
        if (more) more.classList.toggle('hidden', done);
    } catch (e) {
        if (reset) list.innerHTML = '<div class="notif-panel-empty"><b>Could not load history</b>Try again in a moment.</div>';
    }
}

function _clearServerNotifHistory() {
    const doClear = () => fetch('/api/notifications/history', { method: 'DELETE' })
        .then(() => _loadNotifHistory(true))
        .catch(() => { /* best-effort */ });
    if (typeof showConfirmDialog === 'function') {
        showConfirmDialog({
            title: 'Clear notification history?',
            message: 'This permanently removes your journaled notifications. The bell panel is unaffected.',
            confirmText: 'Clear', destructive: true,
        }).then(ok => { if (ok) doClear(); });
    } else { doClear(); }
}

function _notifTimeAgo(ts) {
    const s = Math.floor((Date.now() - ts) / 1000);
    if (s < 5) return 'now';
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    if (m < 60) return `${m}m`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h}h`;
    return `${Math.floor(h / 24)}d`;
}

// ==================================================================================
// Music video download handler — defined at top level so both enhanced and global search can use it
function _downloadMusicVideo(cardEl, video) {
    if (cardEl.classList.contains('downloading') || cardEl.classList.contains('completed')) return;
    cardEl.classList.add('downloading');
    cardEl.onclick = null;

    const playBtn = cardEl.querySelector('.enh-video-play');
    const progressRing = cardEl.querySelector('.enh-video-progress-ring');
    const progressBar = cardEl.querySelector('.enh-video-progress-bar');
    const doneIcon = cardEl.querySelector('.enh-video-done');
    const errorIcon = cardEl.querySelector('.enh-video-error');

    if (playBtn) playBtn.classList.add('hidden');
    if (progressRing) progressRing.classList.remove('hidden');

    fetch('/api/music-video/download', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_id: video.video_id, url: video.url, title: video.title, channel: video.channel }),
    }).then(res => {
        if (!res.ok) throw new Error('Download request failed');
        const circumference = 97.4;
        const pollInterval = setInterval(async () => {
            try {
                const statusRes = await fetch(`/api/music-video/status/${video.video_id}`);
                const status = await statusRes.json();
                if (progressBar && status.progress > 0) {
                    progressBar.style.strokeDashoffset = circumference - (status.progress / 100) * circumference;
                }
                if (status.status === 'completed') {
                    clearInterval(pollInterval);
                    cardEl.classList.remove('downloading');
                    cardEl.classList.add('completed');
                    if (progressRing) progressRing.classList.add('hidden');
                    if (doneIcon) doneIcon.classList.remove('hidden');
                } else if (status.status === 'error') {
                    clearInterval(pollInterval);
                    cardEl.classList.remove('downloading');
                    cardEl.classList.add('errored');
                    if (progressRing) progressRing.classList.add('hidden');
                    if (errorIcon) errorIcon.classList.remove('hidden');
                    cardEl.onclick = () => _downloadMusicVideo(cardEl, video);
                }
            } catch (e) { }
        }, 500);
    }).catch(e => {
        cardEl.classList.remove('downloading');
        if (progressRing) progressRing.classList.add('hidden');
        if (playBtn) playBtn.classList.remove('hidden');
        if (errorIcon) errorIcon.classList.remove('hidden');
        cardEl.onclick = () => _downloadMusicVideo(cardEl, video);
    });
}

// Global search video click — decodes base64 video data and delegates to _downloadMusicVideo
function _gsClickVideo(cardEl) {
    try {
        const encoded = cardEl.dataset.video;
        const video = JSON.parse(decodeURIComponent(escape(atob(encoded))));
        _downloadMusicVideo(cardEl, video);
    } catch (e) {
        console.error('Failed to parse video data:', e);
    }
}

// GLOBAL SEARCH BAR — Spotlight-style search from anywhere
// ==================================================================================

// Popover-only state. Query/source/cache/config all live in `_gsController`
// (shared with the Search page via createSearchController in shared-helpers.js).
const _gsState = {
    active: false,
    _lastInteraction: 0,
    debounceTimer: null,
};

// Shared source-picker controller — built on DOM-ready in `_doInit`.
let _gsController = null;

// initGlobalSearch went with the floating search bar's markup. it bound
// Ctrl/Cmd K and / on every page; Ctrl/Cmd K is the help palette's now
// (features/help/host.tsx), which also hands a name to the Search page.

// On load, seed the overlay-apply + collection-sync tasks so the bell reflects a
// job that was already running before this page connected (the socket keeps them
// live thereafter).
(function _overlayTaskInit() {
    const run = () => setTimeout(() => {
        if (typeof _seedOverlayTask === 'function') _seedOverlayTask();
        if (typeof _seedCollectionSyncTask === 'function') _seedCollectionSyncTask();
        if (typeof _seedCollectionArtTask === 'function') _seedCollectionArtTask();
        if (typeof _seedVideoBulkTask === 'function') _seedVideoBulkTask();
    }, 1200);
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run);
    else run();
})();

function _gsUpdateVisibility() {
    const bar = document.getElementById('gsearch-bar');
    const aura = document.getElementById('gsearch-aura');
    if (!bar) return;
    // Hide on pages where global search doesn't belong, and always on the
    // video side (the global/music search is music-only).
    const _gsHidePages = new Set(['search', 'downloads', 'settings', 'help', 'issues', 'import', 'library']);
    const onVideoSide = document.body.getAttribute('data-side') === 'video';
    const onHidePage = onVideoSide || (typeof currentPage !== 'undefined' && _gsHidePages.has(currentPage));
    bar.style.display = onHidePage ? 'none' : '';
    if (aura) aura.classList.toggle('hidden', onHidePage);
    if (onHidePage && _gsState.active) _gsDeactivate();
}

function _gsDeactivate() {
    const bar = document.getElementById('gsearch-bar');
    const aura = document.getElementById('gsearch-aura');
    const shortcut = document.getElementById('gsearch-shortcut');
    if (bar) bar.classList.remove('active');
    if (aura) aura.classList.remove('active');
    if (shortcut) shortcut.style.display = '';
    _gsState.active = false;
    _gsHideResults();
}

function _gsHideResults() {
    const r = document.getElementById('gsearch-results');
    if (r) r.classList.remove('visible');
}

function _gsShowResults() {
    const r = document.getElementById('gsearch-results');
    if (r && r.innerHTML.trim()) r.classList.add('visible');
}

function _gsNavigateToSearchPage(query, src) {
    _gsDeactivate();
    if (typeof navigateToPage !== 'function') return;
    navigateToPage('search');
    // After the page mounts, mirror the query into whichever input drives the
    // requested source. Soulseek goes through the basic-search file flow, not
    // the enhanced metadata flow — without this branch the Search page would
    // run /api/enhanced-search instead of /api/search and the user would get
    // metadata results when they clicked the Soulseek icon.
    setTimeout(() => {
        if (src === 'soulseek') {
            // Sync the query into the search page BEFORE clicking the Soulseek
            // icon: the click hands off whatever query that page is holding,
            // and it keeps its query across navigation, so without this the
            // widget's term would lose to one from a previous visit.
            if (typeof window._searchPageSetQuery === 'function') {
                window._searchPageSetQuery(query || '');
            }
            const soulseekIcon = document.querySelector('#enh-source-row [data-source="soulseek"]');
            if (soulseekIcon) soulseekIcon.click();
            // No fallback branch: the icon row is React-rendered with the page,
            // so it is there whenever the page is. The old one poked at
            // #basic-search-section and called performDownloadsSearch, neither
            // of which exists any more.
            return;
        }
        const input = document.getElementById('enhanced-search-input');
        if (input && query) {
            input.value = query;
            input.dispatchEvent(new Event('input', { bubbles: true }));
        }
    }, 300);
}

// Re-render the results body + fallback banner whenever the controller's
// state changes (cache hit, fetch settle, query reset). The icon row itself
// is rendered by the controller into `#gsearch-source-row`.
function _gsRenderFromState(state) {
    const results = document.getElementById('gsearch-results');
    const body = document.getElementById('gsearch-body');
    if (!results || !body) return;

    // Fallback banner — independent of body content.
    const banner = document.getElementById('gsearch-fallback-banner');
    const activeSrc = state.activeSource;
    const actual = state.fallbacks[activeSrc];
    if (banner) {
        if (actual && actual !== activeSrc) {
            const clicked = (SOURCE_LABELS[activeSrc] || {}).text || activeSrc;
            const served = (SOURCE_LABELS[actual] || {}).text || actual;
            banner.textContent = `${clicked} unavailable — showing ${served}.`;
            banner.classList.remove('hidden');
        } else {
            banner.classList.add('hidden');
        }
    }

    // Soulseek has its own dedicated handler (navigate to /search); there's
    // nothing to render in the popover.
    if (activeSrc === 'soulseek') return;

    const cached = state.sources[activeSrc];
    const isLoading = state.loadingSources.has(activeSrc);
    const query = state.query;

    // No query yet — prompt.
    if (!query) {
        body.innerHTML = '<div class="gsearch-empty">Type to search…</div>';
        results.classList.add('visible');
        return;
    }

    // In-flight, nothing cached yet — loading state.
    if (isLoading && !cached) {
        const info = SOURCE_LABELS[activeSrc];
        body.innerHTML = `<div class="gsearch-loading"><div class="server-search-spinner"></div>Searching ${_escToast((info && info.text) || activeSrc)}...</div>`;
        results.classList.add('visible');
        return;
    }

    // No cache, not loading — source switch before fetch fired (e.g. empty query).
    if (!cached) {
        body.innerHTML = '<div class="gsearch-empty">Click the source above to search.</div>';
        results.classList.add('visible');
        return;
    }

    // Music Videos — video grid instead of regular sections.
    if (activeSrc === 'youtube_videos') {
        const videos = cached.videos || [];
        let h = `<div class="gsearch-results-header"><span class="gsearch-results-title">Results</span><span class="gsearch-results-count">${videos.length} videos</span></div>`;
        h += '<div class="gsearch-results-body">';
        if (videos.length === 0) {
            h += `<div class="gsearch-empty">No music videos found for "${_escToast(query)}"</div>`;
        } else {
            h += '<div class="gsearch-section-header">🎬 Music Videos</div>';
            h += '<div class="enh-video-grid">';
            h += videos.map(v => {
                const dur = v.duration ? `${Math.floor(v.duration / 60)}:${String(v.duration % 60).padStart(2, '0')}` : '';
                const views = v.view_count >= 1000000 ? `${(v.view_count / 1000000).toFixed(1)}M` : v.view_count >= 1000 ? `${(v.view_count / 1000).toFixed(1)}K` : (v.view_count || '');
                const vJson = btoa(unescape(encodeURIComponent(JSON.stringify(v))));
                return `<div class="enh-video-card" data-video-id="${v.video_id}" data-video="${vJson}" onclick="_gsClickVideo(this)">
                    <div class="enh-video-thumb"><img src="${v.thumbnail}" alt="" loading="lazy" onerror="this.style.display='none'"><div class="enh-video-play">▶</div>
                    <div class="enh-video-progress-ring hidden"><svg viewBox="0 0 36 36"><circle class="enh-video-progress-bg" cx="18" cy="18" r="15.5" fill="none" stroke="rgba(255,255,255,0.15)" stroke-width="3"/><circle class="enh-video-progress-bar" cx="18" cy="18" r="15.5" fill="none" stroke="rgb(var(--accent-rgb))" stroke-width="3" stroke-dasharray="97.4" stroke-dashoffset="97.4" stroke-linecap="round" transform="rotate(-90 18 18)"/></svg></div>
                    <div class="enh-video-done hidden">✓</div><div class="enh-video-error hidden">✗</div>
                    ${dur ? `<span class="enh-video-duration">${dur}</span>` : ''}</div>
                    <div class="enh-video-info"><div class="enh-video-title">${_escToast(v.title)}</div><div class="enh-video-channel">${_escToast(v.channel)}${views ? ` · ${views} views` : ''}</div></div>
                </div>`;
            }).join('');
            h += '</div>';
        }
        h += '</div>';
        body.innerHTML = h;
        results.classList.add('visible');
        return;
    }

    // Standard metadata source — library + artists + albums + singles + tracks.
    const dbArtists = cached.db_artists || [];
    const artists = cached.artists || [];
    const allAlbums = cached.albums || [];
    const albums = allAlbums.filter(a => !a.album_type || a.album_type === 'album' || a.album_type === 'compilation');
    const singles = allAlbums.filter(a => a.album_type === 'single' || a.album_type === 'ep');
    const tracks = cached.tracks || [];
    const total = dbArtists.length + artists.length + albums.length + singles.length + tracks.length;

    if (total === 0) {
        body.innerHTML = `<div class="gsearch-empty">No results for "${_escToast(query)}"<br><span style="font-size:10px;opacity:0.5">Try different keywords or check spelling</span></div>`;
        results.classList.add('visible');
        return;
    }

    const srcLabel = (SOURCE_LABELS[activeSrc] || {}).text || activeSrc || '';

    let h = '';
    h += `<div class="gsearch-results-header"><span class="gsearch-results-title">Results</span><span class="gsearch-results-count">${total} items</span></div>`;
    h += '<div class="gsearch-results-body">';

    if (dbArtists.length) {
        h += '<div class="gsearch-section-header">📚 In Your Library</div><div class="gsearch-grid">';
        h += dbArtists.map(a => `<a class="gsearch-item" href="${a.library_v2_id ? `/library?artist=${encodeURIComponent(a.library_v2_id)}` : (a.id ? buildArtistDetailPath(a.id, null) : '#')}" onclick="_gsDeactivate()" style="text-decoration:none;color:inherit;">${a.image_url ? `<div class="gsearch-item-art"><img src="${a.image_url}" loading="lazy" onerror="this.parentElement.textContent='🎤'"></div>` : '<div class="gsearch-item-art">🎤</div>'}<div class="gsearch-item-info"><div class="gsearch-item-title">${_escToast(a.name)}</div><div class="gsearch-item-sub">Library</div></div></a>`).join('');
        h += '</div>';
    }

    if (artists.length) {
        h += `<div class="gsearch-section-header">🎤 Artists <span class="gsearch-source-badge">${srcLabel}</span></div><div class="gsearch-grid" id="gsearch-artists-grid">`;
        h += artists.map(a => `<a class="gsearch-item" href="${a.id ? buildArtistDetailPath(a.id, activeSrc || null) : '#'}" onclick="_gsDeactivate()" ${!a.image_url ? `data-artist-id="${a.id}" data-needs-image="true" data-artist-name="${_escAttr(a.name)}"` : ''} style="text-decoration:none;color:inherit;">${a.image_url ? `<div class="gsearch-item-art"><img src="${a.image_url}" loading="lazy" onerror="this.parentElement.textContent='🎤'"></div>` : '<div class="gsearch-item-art">🎤</div>'}<div class="gsearch-item-info"><div class="gsearch-item-title">${_escToast(a.name)}</div></div></a>`).join('');
        h += '</div>';
    }

    if (albums.length) {
        h += `<div class="gsearch-section-header">💿 Albums <span class="gsearch-source-badge">${srcLabel}</span></div><div class="gsearch-grid">`;
        h += albums.map(a => {
            const ar = a.artist || (a.artists ? a.artists.join(', ') : '');
            const yr = a.release_date ? a.release_date.substring(0, 4) : '';
            const img = (a.image_url || '').replace(/'/g, "\\'");
            return `<div class="gsearch-item" onclick="_gsClickAlbum('${a.id}', '${_escJs(a.name)}', '${_escJs(ar)}', '${img}', '${activeSrc}')"><div class="gsearch-item-art">${a.image_url ? `<img src="${a.image_url}" loading="lazy" onerror="this.parentElement.textContent='💿'">` : '💿'}</div><div class="gsearch-item-info"><div class="gsearch-item-title">${_escToast(a.name)}</div><div class="gsearch-item-sub">${_escToast(ar)}${yr ? ` · ${yr}` : ''}</div></div></div>`;
        }).join('');
        h += '</div>';
    }

    if (singles.length) {
        h += `<div class="gsearch-section-header">🎶 Singles & EPs <span class="gsearch-source-badge">${srcLabel}</span></div><div class="gsearch-grid">`;
        h += singles.map(a => {
            const ar = a.artist || (a.artists ? a.artists.join(', ') : '');
            const img = (a.image_url || '').replace(/'/g, "\\'");
            return `<div class="gsearch-item" onclick="_gsClickAlbum('${a.id}', '${_escJs(a.name)}', '${_escJs(ar)}', '${img}', '${activeSrc}')"><div class="gsearch-item-art">${a.image_url ? `<img src="${a.image_url}" loading="lazy" onerror="this.parentElement.textContent='🎶'">` : '🎶'}</div><div class="gsearch-item-info"><div class="gsearch-item-title">${_escToast(a.name)}</div><div class="gsearch-item-sub">${_escToast(ar)}</div></div></div>`;
        }).join('');
        h += '</div>';
    }

    if (tracks.length) {
        h += `<div class="gsearch-section-header">🎵 Tracks <span class="gsearch-source-badge">${srcLabel}</span></div><div class="gsearch-track-list">`;
        h += tracks.map(t => {
            const ar = t.artist || (t.artists ? t.artists.join(', ') : '');
            const dur = t.duration_ms ? `${Math.floor(t.duration_ms / 60000)}:${String(Math.floor((t.duration_ms % 60000) / 1000)).padStart(2, '0')}` : '';
            return `<div class="gsearch-track" onclick="_gsClickTrack('${_escJs(ar)}', '${_escJs(t.name)}', '${_escJs(t.album || '')}', '${_escJs(t.id || '')}', '${_escJs(t.image_url || '')}', ${t.duration_ms || 0})"><div class="gsearch-item-art" style="width:32px;height:32px;border-radius:6px">${t.image_url ? `<img src="${t.image_url}" loading="lazy" onerror="this.parentElement.textContent='🎵'">` : '🎵'}</div><div class="gsearch-item-info"><div class="gsearch-item-title">${_escToast(t.name)}</div><div class="gsearch-item-sub">${_escToast(ar)}${t.album ? ` · ${_escToast(t.album)}` : ''}</div></div><div class="gsearch-track-dur">${dur}</div><button class="gsearch-play-btn" onclick="event.stopPropagation(); _gsPlayTrack('${_escJs(t.name)}', '${_escJs(ar)}', '${_escJs(t.album || '')}')" title="Stream">▶</button></div>`;
        }).join('');
        h += '</div>';
    }

    h += '</div>';
    body.innerHTML = h;
    results.classList.add('visible');

    // Lazy load artist images for sources that don't provide them (iTunes/Deezer).
    _gsLazyLoadArtistImages();

    // Library ownership check — adds "In Library" badges + swaps play buttons.
    // Idempotent enough to run on every render with a cache hit; the old flow
    // also fired it on both cache-hit and fetch-settle.
    setTimeout(() => _gsLibraryCheck(), 200);
}

async function _gsLazyLoadArtistImages() {
    const grid = document.getElementById('gsearch-artists-grid');
    if (!grid) return;
    const cards = grid.querySelectorAll('[data-needs-image="true"]');
    if (cards.length === 0) return;
    const activeSrc = (_gsController && _gsController.state.activeSource) || 'spotify';

    for (const card of cards) {
        const artistId = card.dataset.artistId;
        if (!artistId) continue;
        try {
            // Pass the artist name so MusicBrainz lookups (which have no
            // artist art) can resolve the image by name on a fallback source.
            const params = new URLSearchParams({ source: activeSrc });
            if (card.dataset.artistName) params.set('name', card.dataset.artistName);
            const res = await fetch(`/api/artist/${artistId}/image?${params}`);
            const data = await res.json();
            if (data.success && data.image_url) {
                const artDiv = card.querySelector('.gsearch-item-art');
                if (artDiv) artDiv.innerHTML = `<img src="${escapeHtml(data.image_url)}" loading="lazy" onerror="this.parentElement.textContent='🎤'">`;
                card.removeAttribute('data-needs-image');
            }
        } catch (e) { /* ignore */ }
    }
}

async function _gsClickAlbum(albumId, albumName, artistName, imageUrl, source) {
    _gsDeactivate();
    // Same flow as handleEnhancedSearchAlbumClick — fetch album, open download modal
    showLoadingOverlay('Loading album...');
    try {
        const params = new URLSearchParams({ name: albumName, artist: artistName });
        if (source && source !== 'spotify') params.set('source', source);
        const response = await fetch(`/api/spotify/album/${albumId}?${params}`);
        if (!response.ok) throw new Error(`Failed to load album: ${response.status}`);
        const albumData = await response.json();

        if (!albumData || !albumData.tracks || albumData.tracks.length === 0) {
            hideLoadingOverlay();
            showToast(`No tracks available for "${albumName}"`, 'warning');
            return;
        }

        const enrichedTracks = albumData.tracks.map(t => ({
            ...t,
            album: { name: albumData.name, id: albumData.id, album_type: albumData.album_type || 'album', images: albumData.images || [], release_date: albumData.release_date, total_tracks: albumData.total_tracks }
        }));

        const virtualPlaylistId = `enhanced_search_album_${albumId}`;
        const firstArtist = (albumData.artists || [])[0] || {};
        const artistObj = { id: firstArtist.id || '', name: firstArtist.name || artistName, source: source || '' };
        const albumObj = { name: albumData.name, id: albumData.id, album_type: albumData.album_type || 'album', images: albumData.images || [], release_date: albumData.release_date, total_tracks: albumData.total_tracks, artists: albumData.artists || [{ name: artistName }] };

        await openDownloadMissingModalForArtistAlbum(virtualPlaylistId, `[${artistName}] ${albumData.name}`, enrichedTracks, albumObj, artistObj, false);

        // Register download bubble (same pattern as enhanced search)
        registerSearchDownload(
            {
                id: albumData.id,
                name: albumData.name,
                artist: artistName,
                image_url: albumData.images?.[0]?.url || imageUrl || null,
                images: albumData.images || []
            },
            'album',
            virtualPlaylistId,
            artistName
        );

    } catch (e) {
        hideLoadingOverlay();
        showToast('Failed to load album: ' + e.message, 'error');
    }
}

async function _gsClickTrack(artistName, trackName, albumName, trackId, imageUrl, durationMs) {
    _gsDeactivate();

    // Build enriched track + open download modal directly (same as enhanced search)
    const virtualPlaylistId = `gsearch_track_${trackId || (artistName + '_' + trackName).replace(/\s/g, '_')}`;
    const enrichedTrack = {
        id: trackId || '',
        name: trackName,
        artists: [artistName],
        album: { name: albumName || '', id: null, album_type: 'single', images: imageUrl ? [{ url: imageUrl }] : [], total_tracks: 1 },
        duration_ms: durationMs || 0,
        image_url: imageUrl || '',
    };
    const albumObject = {
        name: albumName || '', id: null, album_type: 'single',
        images: imageUrl ? [{ url: imageUrl }] : [],
        artists: [{ name: artistName }], total_tracks: 1,
    };
    const artistObject = { id: null, name: artistName };
    const playlistName = `${artistName} - ${trackName}`;

    try {
        showLoadingOverlay('Loading track...');
        await openDownloadMissingModalForArtistAlbum(
            virtualPlaylistId, playlistName, [enrichedTrack], albumObject, artistObject, false
        );

        // Register download bubble (same pattern as enhanced search)
        registerSearchDownload(
            {
                id: trackId || '',
                name: trackName,
                artist: artistName,
                image_url: imageUrl || null,
                images: imageUrl ? [{ url: imageUrl }] : []
            },
            'track',
            virtualPlaylistId,
            artistName
        );
    } catch (e) {
        console.error('Error opening track download:', e);
        // Fallback: navigate to the unified Search page
        navigateToPage('search');
        setTimeout(() => {
            const input = document.getElementById('enhanced-search-input');
            if (input) { input.value = `${artistName} ${trackName}`.trim(); input.dispatchEvent(new Event('input')); }
        }, 300);
    } finally {
        hideLoadingOverlay();
    }
}

async function _gsPlayTrack(trackName, artistName, albumName) {
    try {
        showToast('Searching for stream...', 'info');
        const res = await fetch('/api/enhanced-search/stream-track', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track_name: trackName, artist_name: artistName, album_name: albumName })
        });
        const data = await res.json();
        if (data.success && data.result) {
            if (typeof startStream === 'function') {
                startStream(data.result);
            } else {
                showToast('Streaming not available', 'error');
            }
        } else {
            showToast(data.error || 'No stream found', 'error');
        }
    } catch (e) {
        showToast('Stream failed: ' + e.message, 'error');
    }
}

// Async library check for global search results — adds badges + swaps play buttons
async function _gsLibraryCheck() {
    try {
        if (!_gsController) return;
        const src = _gsController.state.sources[_gsController.state.activeSource] || {};
        const allAlbums = src.albums || [];
        const albums = allAlbums.filter(a => !a.album_type || a.album_type === 'album' || a.album_type === 'compilation');
        const singles = allAlbums.filter(a => a.album_type === 'single' || a.album_type === 'ep');
        const tracks = src.tracks || [];
        if (!allAlbums.length && !tracks.length) return;

        const res = await fetch('/api/enhanced-search/library-check', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                albums: allAlbums.map(a => ({ name: a.name, artist: a.artist || (a.artists ? a.artists.join(', ') : '') })),
                tracks: tracks.map(t => ({ name: t.name, artist: t.artist || (t.artists ? t.artists.join(', ') : '') })),
            })
        });
        const checkData = await res.json();

        // Add "In Library" badges to albums — match by index against allAlbums order
        const albumResults = checkData.albums || [];
        let albumIdx = 0;
        // Albums section
        document.querySelectorAll('#gsearch-results .gsearch-results-body').forEach(body => {
            // Find all gsearch-item elements and tag ones that are albums
            const sections = body.querySelectorAll('.gsearch-section-header');
            sections.forEach(header => {
                const text = header.textContent;
                const isAlbumSection = text.includes('Albums') || text.includes('Singles');
                if (!isAlbumSection) return;
                const grid = header.nextElementSibling;
                if (!grid) return;
                const items = grid.querySelectorAll('.gsearch-item');
                items.forEach(item => {
                    if (albumIdx < albumResults.length && albumResults[albumIdx]) {
                        if (!item.querySelector('.gsearch-item-badge')) {
                            const badge = document.createElement('span');
                            badge.className = 'gsearch-item-badge';
                            badge.textContent = 'In Library';
                            item.appendChild(badge);
                        }
                    }
                    albumIdx++;
                });
            });
        });

        // Tag tracks + swap play buttons for library playback
        const trackResults = checkData.tracks || [];
        const trackEls = document.querySelectorAll('#gsearch-results .gsearch-track');
        trackEls.forEach((el, i) => {
            const tr = trackResults[i];
            if (tr && tr.in_library) {
                // Add badge
                if (!el.querySelector('.gsearch-item-badge')) {
                    const badge = document.createElement('span');
                    badge.className = 'gsearch-item-badge';
                    badge.textContent = 'In Library';
                    badge.style.marginRight = '4px';
                    el.querySelector('.gsearch-track-dur')?.before(badge);
                }

                // Swap play button to library playback
                if (tr.file_path) {
                    const playBtn = el.querySelector('.gsearch-play-btn');
                    if (playBtn) {
                        const newBtn = playBtn.cloneNode(true);
                        newBtn.removeAttribute('onclick');
                        newBtn.title = 'Play from library';
                        newBtn.style.background = 'rgba(76,175,80,0.15)';
                        newBtn.style.color = '#4caf50';
                        newBtn.addEventListener('click', e => {
                            e.stopPropagation();
                            playLibraryTrack(
                                { id: tr.track_id, title: tr.title, file_path: tr.file_path, _stats_image: tr.album_thumb_url || null },
                                tr.album_title || '',
                                tr.artist_name || ''
                            );
                        });
                        playBtn.replaceWith(newBtn);
                    }
                }
            } else if (tr && tr.in_wishlist) {
                if (!el.querySelector('.gsearch-item-badge')) {
                    const badge = document.createElement('span');
                    badge.className = 'gsearch-item-badge gsearch-wishlist-badge';
                    badge.textContent = 'In Wishlist';
                    badge.style.marginRight = '4px';
                    el.querySelector('.gsearch-track-dur')?.before(badge);
                }
            }
        });
    } catch (e) {
        // Non-critical
    }
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    // textContent/innerHTML escapes & < > but NOT a double quote, because a
    // text node does not need one. Almost every caller interpolates the
    // result into a double-quoted ATTRIBUTE, where a raw quote closes the
    // attribute early: a track called 'Crazy (12" mix)' reached MusicBrainz
    // as 'Crazy (12' with everything after it dropped (#1230).
    //
    // Safe in both places: the output is always inserted via innerHTML, so
    // &quot; renders as a plain quote in text and parses correctly in an
    // attribute.
    return div.innerHTML.replace(/"/g, '&quot;');
}

/**
 * Escape a value for safe use inside a single-quoted JS string literal
 * within a double-quoted HTML attribute (e.g. onclick="fn('${val}')").
 *
 * Layer 1 (JS): escape \ and ' so the JS string parses correctly.
 * Layer 2 (HTML): escape &, ", <, > so the HTML attribute parses correctly.
 * The browser applies these in reverse: HTML-decode first, then JS-execute.
 */
function escapeForInlineJs(str) {
    if (str == null) return '';
    return String(str)
        .replace(/\\/g, '\\\\')   // JS: literal backslash
        .replace(/'/g, "\\'")     // JS: single quote
        .replace(/&/g, '&amp;')   // HTML: ampersand
        .replace(/"/g, '&quot;')  // HTML: double quote
        .replace(/</g, '&lt;')    // HTML: less-than
        .replace(/>/g, '&gt;');   // HTML: greater-than
}

function formatArtists(artists) {
    if (!artists || !Array.isArray(artists)) {
        return 'Unknown Artist';
    }

    // Handle both string arrays and object arrays with 'name' property
    const artistNames = artists.map(artist => {
        let artistName;
        if (typeof artist === 'string') {
            artistName = artist;
        } else if (artist && typeof artist === 'object' && artist.name) {
            artistName = artist.name;
        } else {
            artistName = 'Unknown Artist';
        }

        // Clean featured artists from the name
        return cleanArtistName(artistName);
    });

    return artistNames.join(', ') || 'Unknown Artist';
}

async function checkForUpdates() {
    try {
        const res = await fetch('/api/update-check');
        if (!res.ok) return;
        const data = await res.json();
        const btn = document.querySelector('.version-button');
        if (!btn) return;
        if (data.update_available) {
            // Kazimir's severity glow: green = routine release, yellow = major
            // version, red = critical/security. Dismissal is per-version — a
            // NEW release glows again — and a critical release never stays
            // dismissed.
            const updateKey = data.latest_version || data.latest_sha;
            const severity = data.severity || 'update';
            const dismissed = localStorage.getItem('soulsync-update-dismissed');
            if (dismissed !== updateKey || severity === 'critical') {
                btn.classList.remove('update-available--update', 'update-available--major',
                                     'update-available--critical');
                btn.classList.add('update-available', 'update-available--' + severity);
                btn.title = data.latest_version
                    ? ('v' + data.latest_version + ' is available'
                        + (severity === 'critical' ? ' — critical update'
                            : severity === 'major' ? ' — major release' : ''))
                    : 'A new update is available';
                let badge = btn.querySelector('.update-badge');
                if (!badge) {
                    badge = document.createElement('span');
                    badge.className = 'update-badge';
                    btn.appendChild(badge);
                }
                badge.textContent = severity === 'critical' ? 'CRITICAL'
                    : severity === 'major' ? 'MAJOR' : 'UPDATE';
                // Show toast on first detection (not if already notified this session)
                const notified = sessionStorage.getItem('soulsync-update-notified');
                if (notified !== updateKey) {
                    sessionStorage.setItem('soulsync-update-notified', updateKey);
                    const what = data.latest_version
                        ? `SoulSync v${data.latest_version} is available!`
                        : 'A new SoulSync update is available!';
                    showToast(data.is_docker
                        ? what + ' The Docker image will be updated soon.'
                        : what, severity === 'critical' ? 'error' : 'info');
                }
            }
        } else {
            btn.classList.remove('update-available', 'update-available--update',
                                 'update-available--major', 'update-available--critical');
            btn.removeAttribute('title');
            const badge = btn.querySelector('.update-badge');
            if (badge) badge.remove();
        }
    } catch (e) {
        console.debug('Update check failed:', e);
    }
}

async function showVersionInfo() {
    // Check update status before dismissing so we can pass it to the modal
    let updateInfo = null;
    const btn = document.querySelector('.version-button');
    const hadUpdate = btn && btn.classList.contains('update-available');

    // Dismiss update glow when user opens the modal (per-version — a newer
    // release glows again; a critical one re-glows on the next check).
    if (hadUpdate) {
        btn.classList.remove('update-available', 'update-available--update',
                             'update-available--major', 'update-available--critical');
        const badge = btn.querySelector('.update-badge');
        if (badge) badge.remove();
        try {
            const updateRes = await fetch('/api/update-check');
            if (updateRes.ok) {
                updateInfo = await updateRes.json();
                const key = updateInfo.latest_version || updateInfo.latest_sha;
                if (key) {
                    localStorage.setItem('soulsync-update-dismissed', key);
                }
            }
        } catch (e) { /* ignore */ }
    }

    // The release modal is React (webui/src/features/help/release-modal.tsx),
    // published as window.SoulSyncReleaseModal. It reads the one release
    // notes file (release-notes.ts), the same one the help sheet's What's
    // new reads, so a release is written once.
    const version = btn ? btn.textContent.trim().replace(/^v/, '') : '';

    // Reading the notes here counts as having seen them: What's new's chip in
    // the help sheet keys off the same version (Kazimir's stuck dot).
    try {
        if (version) localStorage.setItem('soulsync_helper_version_seen', version);
    } catch (e) { /* storage blocked */ }

    try {
        const modal = window.SoulSyncReleaseModal;
        if (!modal) throw new Error('release modal not loaded');
        modal.open({ version: version || null, update: hadUpdate ? updateInfo : null });
    } catch (error) {
        console.error('Error showing version info:', error);
        showToast('Failed to load version information', 'error');
    }
}

// ===============================
// ADDITIONAL STYLES FOR SEARCH RESULTS
// ===============================

// Add dynamic styles for search results (since they're created dynamically)
const additionalStyles = `
<style>
.search-result-item {
    background: rgba(255, 255, 255, 0.02);
    border: 1px solid rgba(255, 255, 255, 0.05);
    border-radius: 8px;
    padding: 16px;
    margin-bottom: 12px;
    cursor: pointer;
    transition: all 0.2s ease;
}

.search-result-item:hover {
    background: rgba(255, 255, 255, 0.05);
    border-color: rgba(29, 185, 84, 0.2);
}

.result-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 8px;
}

.result-info {
    flex: 1;
    min-width: 0;
}

.result-title {
    font-size: 14px;
    font-weight: 600;
    color: #ffffff;
    margin-bottom: 4px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

.result-artist {
    font-size: 12px;
    color: #b3b3b3;
    margin-bottom: 2px;
}

.result-album {
    font-size: 11px;
    color: #888888;
}

.result-actions {
    display: flex;
    gap: 8px;
    flex-shrink: 0;
}

.stream-button, .download-button {
    padding: 6px 12px;
    border: none;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.2s ease;
}

.stream-button {
    background: rgba(var(--accent-rgb), 0.1);
    color: rgb(var(--accent-light-rgb));
    border: 1px solid rgba(var(--accent-rgb), 0.3);
}

.stream-button:hover {
    background: rgba(29, 185, 84, 0.2);
    border-color: rgba(29, 185, 84, 0.5);
}

.download-button {
    background: rgba(255, 255, 255, 0.05);
    color: rgba(255, 255, 255, 0.8);
    border: 1px solid rgba(255, 255, 255, 0.2);
}

.download-button:hover {
    background: rgba(255, 255, 255, 0.1);
    color: #ffffff;
}

.result-details {
    display: flex;
    gap: 16px;
    font-size: 11px;
    color: rgba(255, 255, 255, 0.6);
}

.result-quality {
    color: rgb(var(--accent-light-rgb));
    font-weight: 500;
}

.no-results, .no-artists, .error {
    text-align: center;
    color: rgba(255, 255, 255, 0.5);
    padding: 40px 20px;
    font-size: 14px;
}

.artist-card {
    background: rgba(255, 255, 255, 0.02);
    border: 1px solid rgba(255, 255, 255, 0.05);
    border-radius: 12px;
    padding: 16px;
    text-align: center;
    cursor: pointer;
    transition: all 0.2s ease;
}

.artist-card:hover {
    background: rgba(255, 255, 255, 0.05);
    border-color: rgba(29, 185, 84, 0.2);
}

.artist-image {
    width: 120px;
    height: 120px;
    margin: 0 auto 12px auto;
    border-radius: 8px;
    overflow: hidden;
    background: rgba(255, 255, 255, 0.05);
}

.artist-image img {
    width: 100%;
    height: 100%;
    object-fit: cover;
}

.artist-placeholder {
    width: 100%;
    height: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 32px;
    color: rgba(255, 255, 255, 0.3);
}

.artist-name {
    font-size: 14px;
    font-weight: 600;
    color: #ffffff;
    margin-bottom: 4px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

.artist-albums {
    font-size: 12px;
    color: #b3b3b3;
}
</style>
`;

// Inject additional styles
document.head.insertAdjacentHTML('beforeend', additionalStyles);

// ============================================================================

