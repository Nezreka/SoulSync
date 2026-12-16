// Chat — Soulseek rooms + private messages, proxied through slskd (/api/chat).
// The chat PAGE is React (webui/src/routes/chat): one page for the whole app,
// handed to the React route from both sidebars. What runs here is app-wide:
// the nav badges, PM + mention toasts, message-this-user, and the renderers,
// card builders and emoji set the React page calls through window.ChatPage.
// chat.js draws no page and polls nothing (see "no page any more" below).
(function () {
    'use strict';

    // what the app-wide parts know. the React page fills it in: who we are
    // (setSelfName, else a lazy /status on the first pushed message), the room
    // it last had open, whether we can send there and whether that room is
    // what it shows now (setRoom: presence, the room's bus off the page,
    // mention toasts), whether it's up at all (setPageUp: while it is, it
    // handles its room's bus itself), and its bus log (setProtocolLog, for
    // the wanted cards)
    var state = {
        room: null,              // the room the chat page last had open
        canSend: false,          // ...and whether we may send there
        viewing: false,          // the page's view is that room (not a DM)
        pageUp: false,           // the React page is mounted
        selfName: '',            // our slskd username (@mention highlighting)
        protocolLog: [],         // the open room's bus events (wanted card badges)
    };

    // Pure string escaping (no DOM): safe in BOTH text and attribute context,
    // and testable under node (tests/js/chat_render_harness.mjs).
    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }
    var attr = esc;   // esc now covers attribute context too

    // ── rich rendering (the !SS1! envelope payload, markdown subset) ─────────
    // EVERYTHING here is remote input wearing a costume: escape FIRST, then
    // apply formatting to the escaped text. Code spans and URLs are pulled out
    // into \u0000-sentinel placeholders before markdown so their contents stay literal.
    // ── Emoji shortcode map (categorized for the picker) ────────────────
    // EMOJI_CATS drives the tabbed picker; EMOJI is the flat lookup used by
    // the :shortcode: renderer — both are built from the same source array.
    var _EMOJI_DATA = [
        // ── Smileys & People ──
        ['smileys', '😀', [
            ['smile',         '😄'], ['grin',          '😁'], ['joy',           '😂'],
            ['rofl',          '🤣'], ['wink',          '😉'], ['blush',         '😊'],
            ['innocent',      '😇'], ['heart_eyes',    '😍'], ['star_struck',   '🤩'],
            ['kissing_heart', '😘'], ['kissing',       '😗'], ['yum',           '😋'],
            ['stuck_out_tongue','😛'],['stuck_out_tongue_wink','😜'],['zany',   '🤪'],
            ['raised_eyebrow','🤨'], ['monocle',       '🧐'], ['nerd',          '🤓'],
            ['sunglasses',    '😎'], ['disguised',     '🥸'], ['partying',      '🥳'],
            ['smirk',         '😏'], ['unamused',      '😒'], ['disappointed',  '😞'],
            ['worried',       '😟'], ['angry',         '😠'], ['rage',          '🤬'],
            ['cry',           '😢'], ['sob',           '😭'], ['scream',        '😱'],
            ['flushed',       '😳'], ['pleading',      '🥺'], ['melting',       '🫠'],
            ['cold_face',     '🥶'], ['hot_face',      '🥵'], ['nauseated',     '🤢'],
            ['mind_blown',    '🤯'], ['sleeping',      '😴'], ['drool',         '🤤'],
            ['thinking',      '🤔'], ['shush',         '🤫'], ['zipper_mouth',  '🤐'],
            ['peeking',       '🫣'], ['salute',        '🫡'], ['dotted_face',   '🫥'],
            ['skull',         '💀'], ['clown',         '🤡'], ['ghost',         '👻'],
            ['alien',         '👽'], ['robot',         '🤖'], ['poop',          '💩'],
            ['money',         '🤑'], ['cowboy',        '🤠'], ['rolling_eyes',  '🙄'],
            ['grimace',       '😬'], ['relieved',      '😌'], ['shrug',         '🤷'],
            ['facepalm',      '🤦'], ['hugs',          '🤗'], ['pensive',       '😔'],
            ['confused',      '😕'], ['upside_down',   '🙃'], ['moai',          '🗿'],
        ]],
        // ── Gestures & Body ──
        ['gestures', '👋', [
            ['thumbsup',      '👍'], ['thumbsdown',    '👎'], ['clap',          '👏'],
            ['wave',          '👋'], ['wave_hand',     '👋'], ['pray',          '🙏'],
            ['handshake',     '🤝'], ['point_up',      '☝️'], ['point_right',   '👉'],
            ['point_left',    '👈'], ['point_down',    '👇'], ['ok_hand',       '👌'],
            ['pinch',         '🤌'], ['v',             '✌️'], ['love_you',      '🤟'],
            ['metal',         '🤘'], ['call_me',       '🤙'], ['crossed',       '🤞'],
            ['muscle',        '💪'], ['brain',         '🧠'], ['eyes',          '👀'],
            ['eye',           '👁️'], ['tongue',        '👅'], ['lips',          '👄'],
            ['palms_up',      '🫴'], ['heart_hands',   '🫶'], ['middle_finger', '🖕'],
            ['raised_fist',   '✊'], ['fist',          '👊'], ['palm',          '🤚'],
            ['pinching',      '🤏'], ['writing',       '✍️'], ['nail_polish',   '💅'],
        ]],
        // ── Hearts & Emotion ──
        ['hearts', '❤️', [
            ['heart',         '❤️'], ['orange_heart',  '🧡'], ['yellow_heart',  '💛'],
            ['green_heart',   '💚'], ['blue_heart',    '💙'], ['purple_heart',  '💜'],
            ['black_heart',   '🖤'], ['white_heart',   '🤍'], ['brown_heart',   '🤎'],
            ['pink_heart',    '🩷'], ['broken_heart',  '💔'], ['heart_fire',    '❤️‍🔥'],
            ['heart_exclamation','❣️'],['two_hearts',  '💕'], ['revolving_hearts','💞'],
            ['heartbeat',     '💓'], ['heartpulse',    '💗'], ['sparkling_heart','💖'],
            ['cupid',         '💘'], ['gift_heart',    '💝'], ['heart_decoration','💟'],
            ['kiss_mark',     '💋'], ['hundred',       '💯'], ['anger',         '💢'],
            ['boom',          '💥'], ['dizzy',         '💫'], ['sweat_drops',   '💦'],
            ['fire',          '🔥'], ['sparkles',      '✨'], ['star',          '⭐'],
            ['glowing_star',  '🌟'], ['shooting_star', '🌠'],
        ]],
        // ── Music & Media ──
        ['music', '🎵', [
            ['notes',         '🎵'], ['musical_note',  '🎶'], ['headphones',    '🎧'],
            ['guitar',        '🎸'], ['cd',            '💿'], ['vinyl',         '📀'],
            ['mic',           '🎤'], ['speaker',       '🔊'], ['mute',          '🔇'],
            ['studio_mic',    '🎙️'], ['radio',         '📻'], ['saxophone',     '🎷'],
            ['accordion',     '🪗'], ['drum',          '🥁'], ['piano',         '🎹'],
            ['trumpet',       '🎺'], ['violin',        '🎻'], ['banjo',         '🪕'],
            ['maracas',       '🪇'], ['long_drum',     '🪘'], ['movie',         '🎬'],
            ['tv',            '📺'], ['camera',        '📷'], ['video_camera',  '📹'],
            ['clapper',       '🎬'], ['film',          '🎞️'], ['projector',     '📽️'],
            ['popcorn',       '🍿'], ['ticket',        '🎫'], ['loudly_crying', '📢'],
            ['bell',          '🔔'], ['mega',          '📣'],
        ]],
        // ── Animals & Nature ──
        ['nature', '🌿', [
            ['dog',           '🐶'], ['cat',           '🐱'], ['fox',           '🦊'],
            ['wolf',          '🐺'], ['bear',          '🐻'], ['panda',         '🐼'],
            ['koala',         '🐨'], ['tiger',         '🐯'], ['lion',          '🦁'],
            ['unicorn',       '🦄'], ['horse',         '🐴'], ['cow',           '🐮'],
            ['pig',           '🐷'], ['frog',          '🐸'], ['monkey',        '🐵'],
            ['chicken',       '🐔'], ['penguin',       '🐧'], ['bird',          '🐦'],
            ['eagle',         '🦅'], ['bat',           '🦇'], ['owl',           '🦉'],
            ['butterfly',     '🦋'], ['bee',           '🐝'], ['ladybug',       '🐞'],
            ['snake',         '🐍'], ['octopus',       '🐙'], ['whale',         '🐋'],
            ['dolphin',       '🐬'], ['fish',          '🐟'], ['shark',         '🦈'],
            ['turtle',        '🐢'], ['dragon',        '🐉'], ['cactus',        '🌵'],
            ['tree',          '🌲'], ['palm_tree',     '🌴'], ['seedling',      '🌱'],
            ['herb',          '🌿'], ['four_leaf',     '🍀'], ['mushroom',      '🍄'],
            ['rose',          '🌹'], ['cherry_blossom','🌸'], ['sunflower',     '🌻'],
            ['rainbow',       '🌈'], ['snowflake',     '❄️'], ['tornado',       '🌪️'],
            ['ocean',         '🌊'], ['crescent_moon', '🌙'], ['sun',           '☀️'],
        ]],
        // ── Food & Drink ──
        ['food', '🍕', [
            ['pizza',         '🍕'], ['hamburger',     '🍔'], ['fries',         '🍟'],
            ['hotdog',        '🌭'], ['taco',          '🌮'], ['burrito',       '🌯'],
            ['sushi',         '🍣'], ['ramen',         '🍜'], ['spaghetti',     '🍝'],
            ['rice',          '🍚'], ['curry',         '🍛'], ['bento',         '🍱'],
            ['egg',           '🥚'], ['pancakes',      '🥞'], ['waffle',        '🧇'],
            ['bacon',         '🥓'], ['steak',         '🥩'], ['croissant',     '🥐'],
            ['bread',         '🍞'], ['bagel',         '🥯'], ['pretzel',       '🥨'],
            ['apple',         '🍎'], ['grapes',        '🍇'], ['watermelon',    '🍉'],
            ['strawberry',    '🍓'], ['peach',         '🍑'], ['mango',         '🥭'],
            ['banana',        '🍌'], ['avocado',       '🥑'], ['ice_cream',     '🍦'],
            ['donut',         '🍩'], ['cookie',        '🍪'], ['cake',          '🎂'],
            ['chocolate',     '🍫'], ['candy',         '🍬'], ['lollipop',      '🍭'],
            ['beers',         '🍻'], ['wine',          '🍷'], ['cocktail',      '🍸'],
            ['champagne',     '🍾'], ['coffee',        '☕'], ['tea',           '🍵'],
            ['bubble_tea',    '🧋'], ['juice',         '🧃'], ['milk',          '🥛'],
            ['beer',          '🍺'], ['tropical_drink','🍹'], ['mate',          '🧉'],
        ]],
        // ── Activities & Sports ──
        ['activities', '🎮', [
            ['trophy',        '🏆'], ['medal',         '🏅'], ['gold_medal',    '🥇'],
            ['silver_medal',  '🥈'], ['bronze_medal',  '🥉'], ['soccer',        '⚽'],
            ['basketball',    '🏀'], ['football',      '🏈'], ['baseball',      '⚾'],
            ['tennis',        '🎾'], ['volleyball',    '🏐'], ['rugby',         '🏉'],
            ['cricket',       '🏏'], ['golf',          '⛳'], ['ping_pong',     '🏓'],
            ['badminton',     '🏸'], ['boxing',        '🥊'], ['skateboard',    '🛹'],
            ['surfing',       '🏄'], ['swimming',      '🏊'], ['biking',        '🚴'],
            ['running',       '🏃'], ['yoga',          '🧘'], ['climbing',      '🧗'],
            ['video_game',    '🎮'], ['joystick',      '🕹️'], ['dice',          '🎲'],
            ['puzzle',        '🧩'], ['chess',         '♟️'], ['dart',          '🎯'],
            ['bowling',       '🎳'], ['billiards',     '🎱'], ['slot_machine',  '🎰'],
            ['fishing',       '🎣'], ['kite',          '🪁'],
        ]],
        // ── Objects & Tools ──
        ['objects', '💡', [
            ['bulb',          '💡'], ['flashlight',    '🔦'], ['candle',        '🕯️'],
            ['gem',           '💎'], ['crown',         '👑'], ['ring',          '💍'],
            ['money_bag',     '💰'], ['dollar',        '💵'], ['credit_card',   '💳'],
            ['chart',         '📈'], ['chart_down',    '📉'], ['calendar',      '📅'],
            ['clipboard',     '📋'], ['pushpin',       '📌'], ['paperclip',     '📎'],
            ['scissors',      '✂️'], ['lock',          '🔒'], ['unlock',        '🔓'],
            ['key',           '🔑'], ['hammer',        '🔨'], ['wrench',        '🔧'],
            ['gear',          '⚙️'], ['magnet',        '🧲'], ['link',          '🔗'],
            ['battery',       '🔋'], ['plug',          '🔌'], ['computer',      '💻'],
            ['phone',         '📱'], ['hourglass',     '⏳'], ['alarm',         '⏰'],
            ['bomb',          '💣'], ['knife',         '🔪'], ['shield',        '🛡️'],
            ['label',         '🏷️'], ['bookmark',      '🔖'], ['package',       '📦'],
            ['mailbox',       '📫'], ['envelope',      '✉️'], ['scroll',        '📜'],
            ['book',          '📖'], ['telescope',     '🔭'], ['microscope',    '🔬'],
            ['pill',          '💊'], ['dna',           '🧬'], ['test_tube',     '🧪'],
        ]],
        // ── Symbols ──
        ['symbols', '✅', [
            ['check',         '✅'], ['x',             '❌'], ['warning',       '⚠️'],
            ['question',      '❓'], ['exclamation',   '❗'], ['no_entry',      '⛔'],
            ['prohibited',    '🚫'], ['recycle',       '♻️'], ['infinity',      '♾️'],
            ['plus',          '➕'], ['minus',         '➖'], ['multiply',      '✖️'],
            ['equals',        '🟰'], ['arrow_right',   '➡️'], ['arrow_left',    '⬅️'],
            ['arrow_up',      '⬆️'], ['arrow_down',    '⬇️'], ['refresh',       '🔄'],
            ['new',           '🆕'], ['free',          '🆓'], ['cool',          '🆒'],
            ['sos',           '🆘'], ['atm',           '🏧'], ['no_sound',      '🔇'],
            ['tada',          '🎉'], ['confetti',      '🎊'], ['balloon',       '🎈'],
            ['ribbon',        '🎀'], ['gift',          '🎁'], ['trophy_sym',    '🏆'],
            ['rocket',        '🚀'], ['airplane',      '✈️'], ['satellite',     '🛰️'],
            ['ufo',           '🛸'], ['anchor',        '⚓'], ['fuel',          '⛽'],
            ['stopwatch',     '⏱️'], ['timer_clock',   '⏲️'], ['world_map',     '🗺️'],
            ['flag_white',    '🏳️'], ['flag_black',    '🏴'], ['pirate_flag',   '🏴‍☠️'],
            ['checkered_flag','🏁'], ['rainbow_flag',  '🏳️‍🌈'],['zap',          '⚡'],
        ]],
    ];

    // Build the flat lookup from the categorized source.
    var EMOJI = {};
    var EMOJI_CATS = [];
    var EMOJI_CAT_TITLES = {
        'animated': '✨ Animated (SoulSync)',
        'smileys': '😀 Smileys & Emotion',
        'animals': '🐶 Animals & Nature',
        'food': '🍔 Food & Drink',
        'activities': '⚽ Activities',
        'travel': '🚀 Travel & Places',
        'objects': '💡 Objects',
        'symbols': '🔣 Symbols',
        'flags': '🚩 Flags'
    };
    _EMOJI_DATA.forEach(function (cat) {
        var slug = cat[0], icon = cat[1], entries = cat[2];
        var names = [];
        entries.forEach(function (pair) { EMOJI[pair[0]] = pair[1]; names.push(pair[0]); });
        EMOJI_CATS.push({ slug: slug, icon: icon, title: EMOJI_CAT_TITLES[slug] || slug, names: names });
    });

    // ── Animated Emojis (Google Fonts Noto Animated WebP CDN) ────────────────
    // High-fps, looped WebP animated emojis for best-in-class chat experience.
    var ANIMATED_EMOJI = {
        'a_fire':         { cp: '1f525',                 u: '🔥',   name: 'fire' },
        'a_party':        { cp: '1f973',                 u: '🥳',   name: 'party' },
        'a_tada':         { cp: '1f389',                 u: '🎉',   name: 'tada' },
        'a_joy':          { cp: '1f602',                 u: '😂',   name: 'joy' },
        'a_rofl':         { cp: '1f923',                 u: '🤣',   name: 'rofl' },
        'a_heart':        { cp: '2764_fe0f',             u: '❤️',   name: 'heart' },
        'a_heart_fire':   { cp: '2764_fe0f_200d_1f525',   u: '❤️‍🔥',  name: 'heart_fire' },
        'a_heart_eyes':   { cp: '1f60d',                 u: '😍',   name: 'heart_eyes' },
        'a_sparkles':     { cp: '2728',                  u: '✨',   name: 'sparkles' },
        'a_star':         { cp: '2b50',                  u: '⭐',   name: 'star' },
        'a_skull':        { cp: '1f480',                 u: '💀',   name: 'skull' },
        'a_rocket':       { cp: '1f680',                 u: '🚀',   name: 'rocket' },
        'a_hundred':      { cp: '1f4af',                 u: '💯',   name: 'hundred' },
        'a_thumbsup':     { cp: '1f44d',                 u: '👍',   name: 'thumbsup' },
        'a_clap':         { cp: '1f44f',                 u: '👏',   name: 'clap' },
        'a_wave':         { cp: '1f44b',                 u: '👋',   name: 'wave' },
        'a_sunglasses':   { cp: '1f60e',                 u: '😎',   name: 'sunglasses' },
        'a_mindblown':    { cp: '1f92f',                 u: '🤯',   name: 'mindblown' },
        'a_sob':          { cp: '1f62d',                 u: '😭',   name: 'sob' },
        'a_melting':      { cp: '1fae0',                 u: '🫠',   name: 'melting' },
        'a_thinking':     { cp: '1f914',                 u: '🤔',   name: 'thinking' },
        'a_pleading':     { cp: '1f97a',                 u: '🥺',   name: 'pleading' },
        'a_scream':       { cp: '1f631',                 u: '😱',   name: 'scream' },
        'a_nerd':         { cp: '1f913',                 u: '🤓',   name: 'nerd' },
        'a_monocle':      { cp: '1f9d0',                 u: '🧐',   name: 'monocle' },
        'a_hot':          { cp: '1f975',                 u: '🥵',   name: 'hot' },
        'a_cold':         { cp: '1f976',                 u: '🥶',   name: 'cold' },
        'a_salute':       { cp: '1fae1',                 u: '🫡',   name: 'salute' },
        'a_money':        { cp: '1f911',                 u: '🤑',   name: 'money' },
        'a_ghost':        { cp: '1f47b',                 u: '👻',   name: 'ghost' },
        'a_alien':        { cp: '1f47d',                 u: '👽',   name: 'alien' },
        'a_robot':        { cp: '1f916',                 u: '🤖',   name: 'robot' },
        'a_poop':         { cp: '1f4a9',                 u: '💩',   name: 'poop' },
        'a_check':        { cp: '2705',                  u: '✅',   name: 'check' },
        'a_boom':         { cp: '1f4a5',                 u: '💥',   name: 'boom' },
        'a_zap':          { cp: '26a1',                  u: '⚡',   name: 'zap' },
        'a_coffee':       { cp: '2615',                  u: '☕',   name: 'coffee' },
        'a_notes':        { cp: '1f3b6',                 u: '🎶',   name: 'notes' },
        'a_guitar':       { cp: '1f3b8',                 u: '🎸',   name: 'guitar' },
        'a_eyes':         { cp: '1f440',                 u: '👀',   name: 'eyes' },
        'a_dance':        { cp: '1f483',                 u: '💃',   name: 'dance' },
        'a_cat':          { cp: '1f431',                 u: '🐱',   name: 'cat' },
        'a_dog':          { cp: '1f415',                 u: '🐕',   name: 'dog' },
        'a_unicorn':      { cp: '1f984',                 u: '🦄',   name: 'unicorn' },
        'a_rainbow':      { cp: '1f308',                 u: '🌈',   name: 'rainbow' },
        'a_crown':        { cp: '1f451',                 u: '👑',   name: 'crown' },
        'a_gem':          { cp: '1f48e',                 u: '💎',   name: 'gem' },
        'a_pizza':        { cp: '1f355',                 u: '🍕',   name: 'pizza' },
        'a_cake':         { cp: '1f382',                 u: '🎂',   name: 'cake' },
        'a_muscle':       { cp: '1f4aa',                 u: '💪',   name: 'muscle' }
    };

    function _animEmojiUrl(key) {
        var info = ANIMATED_EMOJI[key];
        if (!info) return '';
        return 'https://fonts.gstatic.com/s/e/notoemoji/latest/' + info.cp + '/512.webp';
    }

    function _animEmojiStaticUrl(key) {
        var info = ANIMATED_EMOJI[key];
        if (!info) return '';
        return 'https://fonts.gstatic.com/s/e/notoemoji/latest/' + info.cp + '/128.png';
    }

    function _animEmojiImg(key, extraClass) {
        var info = ANIMATED_EMOJI[key];
        if (!info) return '';
        var cls = 'chat-anim-emoji' + (extraClass ? ' ' + extraClass : '');
        return '<img class="' + cls + '" src="' + _animEmojiUrl(key) +
               '" alt="' + attr(info.u) + '" title=":' + key + ':" loading="lazy">';
    }

    // Prepend the Animated category as the primary tab in the picker
    var _animKeys = Object.keys(ANIMATED_EMOJI);
    EMOJI_CATS.unshift({ slug: 'animated', icon: '✨', title: '✨ Animated (SoulSync)', names: _animKeys });

    var EMOJI_CAT_BY_NAME = {};
    EMOJI_CATS.forEach(function (cat) {
        cat.names.forEach(function (n) {
            EMOJI_CAT_BY_NAME[n] = cat;
        });
    });

    var EMOJI_RECENT_KEY = 'soulsync_emoji_recent';

    function _getRecentEmojis() {
        try { return JSON.parse(localStorage.getItem(EMOJI_RECENT_KEY) || '[]').slice(0, 24); }
        catch (e) { return []; }
    }

    function _pushRecentEmoji(em) {
        if (!em) return;
        var clean = em.trim().replace(/^:|:$/g, '');
        var list = _getRecentEmojis().filter(function (e2) { return e2 !== clean && e2 !== em; });
        list.unshift(clean);
        if (list.length > 24) list.length = 24;
        try { localStorage.setItem(EMOJI_RECENT_KEY, JSON.stringify(list)); } catch (e) {}
    }

    var EMOJI_SYNONYMS = {
        'happy': ['smile', 'grinning', 'joy', 'blush', 'a_joy', 'a_party', 'a_sparkles', 'a_thumbsup'],
        'smile': ['smile', 'grinning', 'smiley', 'a_joy', 'blush', 'grin'],
        'laugh': ['joy', 'rofl', 'a_joy', 'a_rofl', 'lol', 'laughing'],
        'lol': ['joy', 'rofl', 'a_joy', 'a_rofl'],
        'love': ['heart', 'heart_eyes', 'a_heart', 'a_heart_fire', 'a_heart_eyes', 'kissing_heart'],
        'heart': ['heart', 'a_heart', 'a_heart_fire', 'a_heart_eyes', 'sparkling_heart', 'heartpulse'],
        'fire': ['fire', 'a_fire', 'a_heart_fire', 'hot', 'a_hot'],
        'lit': ['fire', 'a_fire', 'a_heart_fire'],
        'hot': ['fire', 'a_fire', 'a_hot', 'hot'],
        'party': ['tada', 'a_tada', 'a_party', 'balloon', 'confetti'],
        'celebrate': ['tada', 'a_tada', 'a_party', 'champagne', 'sparkles'],
        'sad': ['sob', 'cry', 'a_sob', 'disappointed', 'pensive'],
        'cry': ['sob', 'a_sob', 'cry', 'pleading', 'a_pleading'],
        'cool': ['sunglasses', 'a_sunglasses'],
        'music': ['notes', 'guitar', 'musical_note', 'a_notes', 'a_guitar', 'headphones', 'sound'],
        'song': ['notes', 'guitar', 'musical_note', 'a_notes', 'a_guitar'],
        'dance': ['dance', 'a_dance', 'party'],
        'cat': ['cat', 'a_cat', 'cat2', 'smile_cat'],
        'dog': ['dog', 'a_dog', 'dog2'],
        'animal': ['cat', 'dog', 'unicorn', 'a_cat', 'a_dog', 'a_unicorn', 'fox', 'panda', 'bear'],
        'food': ['pizza', 'a_pizza', 'burger', 'cake', 'a_cake', 'coffee', 'a_coffee'],
        'pizza': ['pizza', 'a_pizza'],
        'coffee': ['coffee', 'a_coffee', 'tea'],
        'drink': ['coffee', 'a_coffee', 'tea', 'beer', 'cocktail', 'wine_glass'],
        'beer': ['beer', 'beers'],
        'strong': ['muscle', 'a_muscle', 'punch'],
        'muscle': ['muscle', 'a_muscle'],
        'yes': ['check', 'a_check', 'thumbsup', 'a_thumbsup', '100', 'a_hundred', 'white_check_mark', 'ok_hand'],
        'ok': ['ok_hand', 'check', 'a_check', 'thumbsup', 'a_thumbsup'],
        'no': ['x', 'cross_mark', 'prohibited', 'no_entry'],
        'star': ['star', 'a_star', 'sparkles', 'a_sparkles', 'dizzy'],
        'magic': ['sparkles', 'a_sparkles', 'crystal_ball', 'unicorn', 'a_unicorn'],
        'sparkles': ['sparkles', 'a_sparkles', 'star', 'a_star'],
        'thinking': ['thinking', 'a_thinking', 'monocle', 'a_monocle', 'hmm'],
        'skull': ['skull', 'a_skull', 'dead'],
        'dead': ['skull', 'a_skull', 'ghost', 'a_ghost'],
        'money': ['money', 'a_money', 'moneybag', 'dollar', 'gem', 'a_gem'],
        'car': ['car', 'rocket', 'a_rocket'],
        'rocket': ['rocket', 'a_rocket'],
        'mindblown': ['mindblown', 'a_mindblown', 'exploding_head', 'boom', 'a_boom'],
        'boom': ['boom', 'a_boom', 'fire', 'a_fire', 'mindblown', 'a_mindblown'],
        'shock': ['scream', 'a_scream', 'flushed'],
        'alien': ['alien', 'a_alien', 'robot', 'a_robot', 'space_invader'],
        'robot': ['robot', 'a_robot', 'alien', 'a_alien'],
        'wave': ['wave', 'a_wave', 'hand'],
        'clap': ['clap', 'a_clap', 'applause'],
        'sleep': ['sleeping', 'zzz', 'bed'],
        'win': ['trophy', 'crown', 'a_crown', 'first_place', 'medal', '100', 'a_hundred'],
        'crown': ['crown', 'a_crown', 'gem', 'a_gem'],
        'rock': ['guitar', 'a_guitar', 'metal'],
        'guitar': ['guitar', 'a_guitar', 'notes', 'a_notes'],
        'eyes': ['eyes', 'a_eyes', 'see', 'look'],
        'look': ['eyes', 'a_eyes', 'see'],
        'salute': ['salute', 'a_salute'],
        'poop': ['poop', 'a_poop'],
        'nerd': ['nerd', 'a_nerd', 'monocle', 'a_monocle'],
        'ghost': ['ghost', 'a_ghost', 'skull', 'a_skull']
    };

    function _searchEmojis(query) {
        var v = String(query || '').toLowerCase().trim();
        if (!v) return [];
        var allKeys = Object.keys(ANIMATED_EMOJI).concat(Object.keys(EMOJI));
        var seen = {};
        var exactHits = [];
        var prefixHits = [];
        var subHits = [];
        var synHits = [];

        var synMatchingKeys = {};
        Object.keys(EMOJI_SYNONYMS).forEach(function (synWord) {
            if (synWord.indexOf(v) === 0 || v.indexOf(synWord) === 0) {
                (EMOJI_SYNONYMS[synWord] || []).forEach(function (k) {
                    synMatchingKeys[k] = true;
                });
            }
        });

        allKeys.forEach(function (n) {
            if (seen[n]) return;
            var info = ANIMATED_EMOJI[n];
            var cleanName = info ? info.name : n;
            var glyph = info ? info.u : EMOJI[n];
            if (n === v || cleanName === v || glyph === v) {
                seen[n] = true;
                exactHits.push(n);
            } else if (n.indexOf(v) === 0 || cleanName.indexOf(v) === 0) {
                seen[n] = true;
                prefixHits.push(n);
            } else if (n.indexOf(v) > -1 || cleanName.indexOf(v) > -1) {
                seen[n] = true;
                subHits.push(n);
            } else if (synMatchingKeys[n] || (info && synMatchingKeys[info.name])) {
                seen[n] = true;
                synHits.push(n);
            }
        });

        return exactHits.concat(prefixHits, subHits, synHits);
    }

    function _isJumboji(text) {
        if (!text) return false;
        var trimmed = text.trim();
        var tokens = trimmed.split(/\s+/);
        if (!tokens.length || tokens.length > 3) return false;
        for (var i = 0; i < tokens.length; i++) {
            var tok = tokens[i];
            var sm = tok.match(/^:([a-z0-9_+-]+):$/);
            if (sm && (ANIMATED_EMOJI[sm[1]] || EMOJI[sm[1]])) continue;
            try {
                if (/^(\p{Extended_Pictographic}|\p{Emoji_Presentation}|\u200d|[\uFE0E\uFE0F])+$/u.test(tok)) continue;
            } catch (e) {}
            return false;
        }
        return true;
    }
    var URL_RE = /(https?:\/\/[^\s]+)/g;

    function _trimUrl(u) {
        // trailing sentence punctuation is chat, not URL
        var m = u.match(/[.,;:!?)\]]+$/);
        return m ? u.slice(0, -m[0].length) : u;
    }

    function _classifyUrl(u) {
        var raw = (u || '').replace(/&amp;/g, '&').toLowerCase();
        if (raw.indexOf('youtube.com') > -1 || raw.indexOf('youtu.be') > -1) {
            return { cls: 'chat-link--yt', brand: 'YouTube' };
        }
        if (raw.indexOf('spotify.com') > -1) {
            return { cls: 'chat-link--spotify', brand: 'Spotify' };
        }
        if (raw.indexOf('soundcloud.com') > -1) {
            return { cls: 'chat-link--sc', brand: 'SoundCloud' };
        }
        if (raw.indexOf('bandcamp.com') > -1) {
            return { cls: 'chat-link--bc', brand: 'Bandcamp' };
        }
        if (raw.indexOf('deezer.com') > -1) {
            return { cls: 'chat-link--dz', brand: 'Deezer' };
        }
        if (raw.indexOf('music.apple.com') > -1) {
            return { cls: 'chat-link--apple', brand: 'Apple Music' };
        }
        if (raw.indexOf('github.com') > -1) {
            return { cls: 'chat-link--github', brand: 'GitHub' };
        }
        if (raw.indexOf('wikipedia.org') > -1) {
            return { cls: 'chat-link--wiki', brand: 'Wikipedia' };
        }
        if (raw.indexOf('reddit.com') > -1) {
            return { cls: 'chat-link--reddit', brand: 'Reddit' };
        }
        return { cls: 'chat-link--web', brand: '' };
    }

    function _linkHtml(u) {
        // u is already-escaped text (esc ran first) — safe in attr + label.
        var info = _classifyUrl(u);
        return '<a class="chat-link ' + info.cls + '" href="' + u + '" target="_blank" rel="noopener noreferrer">' + u + '</a>';
    }

    // ── embeds (richchat P3): click-to-load, never auto-load ─────────────────
    // Loading a remote image reveals your IP to whoever hosts it — so nothing
    // fetches until the reader clicks the chip. Works for BOTH rich and plain
    // messages (rendering is our choice, not the sender's).
    var IMG_RE = /\.(png|jpe?g|gif|webp|avif)(\?[^\s]*)?$/i;

    function _ytId(u) {
        // u is escaped text: undo &amp; on a PARSING COPY only
        var raw = u.replace(/&amp;/g, '&');
        var m = raw.match(/youtube\.com\/watch\?(?:[^\s&]*&)*v=([A-Za-z0-9_-]{6,20})/) ||
                raw.match(/youtu\.be\/([A-Za-z0-9_-]{6,20})/) ||
                raw.match(/youtube\.com\/shorts\/([A-Za-z0-9_-]{6,20})/);
        return m ? m[1] : null;
    }

    function _spotifyEmbedInfo(u) {
        var raw = u.replace(/&amp;/g, '&');
        var m = raw.match(/open\.spotify\.com\/(track|album|playlist|episode)\/([A-Za-z0-9]{15,30})/i);
        return m ? { type: m[1].toLowerCase(), id: m[2] } : null;
    }

    function _deezerEmbedInfo(u) {
        var raw = u.replace(/&amp;/g, '&');
        var m = raw.match(/deezer\.com\/(?:[a-z]{2}\/)?(track|album|playlist)\/([0-9]{3,15})/i);
        return m ? { type: m[1].toLowerCase(), id: m[2] } : null;
    }

    function _soundcloudEmbedInfo(u) {
        var raw = u.replace(/&amp;/g, '&');
        var m = raw.match(/^https?:\/\/(?:www\.)?soundcloud\.com\/([A-Za-z0-9_-]+)\/([A-Za-z0-9_-]+)(?:[?#]|$)/i);
        if (m && m[1] !== 'you' && m[1] !== 'discover' && m[1] !== 'stream' && m[1] !== 'search' && m[1] !== 'upload') {
            return { user: m[1], track: m[2] };
        }
        return null;
    }

    // ── SoulSync deep links (richchat P4) ────────────────────────────────────
    // Paste your address bar and every SoulSync renders it as a LOCAL link:
    // the sharer's host is theirs, only the path travels. Whitelisted shapes
    // only — and NEVER 'library'-source video paths (those ids are local db
    // rows; on another install they'd open a random title). tmdb ids and
    // artist source-ids are universal.
    var SS_PATH_RE = /\/(artist-detail\/[a-z0-9_-]{1,32}\/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}|video-detail\/tmdb\/(?:movie|show)\/\d{1,10})(?:$|[?#])/;

    function _ssChip(path, label) {
        // path is regex-whitelisted above — attribute-safe by shape
        return ' <a class="chat-embed-chip chat-ss-chip" href="' + path +
            '" title="Open in SoulSync">↪ ' + label + '</a>';
    }

    function _ssPathChip(u) {
        var m = u.replace(/&amp;/g, '&').match(SS_PATH_RE);
        if (!m) return '';
        var path = '/' + m[1];
        var label = path.indexOf('/artist-detail/') === 0 ? '🎵 open artist'
            : (path.indexOf('/movie/') > -1 ? '🎬 open movie' : '📺 open show');
        return _ssChip(path, label);
    }

    // GIFs picked from the in-app search auto-render: these CDNs are the two
    // the picker can produce, single well-known hosts — unlike arbitrary image
    // links, which stay click-to-load.
    var GIF_CDN_RE = /^https?:\/\/((media|c)\.tenor\.com|media\d*\.giphy\.com)\//i;

    function _linkWithEmbeds(u) {
        if (GIF_CDN_RE.test(u)) {
            return '<img class="chat-embed-img chat-gif" loading="lazy" ' +
                'referrerpolicy="no-referrer" src="' + u + '" alt="GIF">';
        }
        var html = _linkHtml(u);
        var yt = _ytId(u);
        if (yt) {
            // id is regex-constrained to [A-Za-z0-9_-] — attribute-safe by shape
            return html + ' <button type="button" class="chat-embed-chip chat-embed-chip--yt" data-chat-embed-yt="' +
                yt + '" title="Play YouTube video inline in chat">▶ play</button>' +
                ' <button type="button" class="chat-embed-action chat-embed-action--jbx" data-chat-jbx-add="' +
                yt + '" title="Queue to Room Jukebox">🎵 jukebox</button>';
        }
        var sp = _spotifyEmbedInfo(u);
        if (sp) {
            return html + ' <button type="button" class="chat-embed-chip chat-embed-chip--sp" data-chat-embed-spotify="' +
                sp.type + '/' + sp.id + '" title="Open Spotify player inline">🟢 spotify</button>';
        }
        var dz = _deezerEmbedInfo(u);
        if (dz) {
            return html + ' <button type="button" class="chat-embed-chip chat-embed-chip--dz" data-chat-embed-deezer="' +
                dz.type + '/' + dz.id + '" title="Open Deezer player inline">💜 deezer</button>';
        }
        var sc = _soundcloudEmbedInfo(u);
        if (sc) {
            return html + ' <button type="button" class="chat-embed-chip chat-embed-chip--sc" data-chat-embed-sc="' +
                encodeURIComponent(u) + '" title="Open SoundCloud player inline">☁ soundcloud</button>';
        }
        if (IMG_RE.test(u)) {
            return html + ' <button type="button" class="chat-embed-chip" data-chat-embed-img="' +
                u + '" title="Load this image (reveals your IP to its host)">🖼 show</button>';
        }
        return html + _ssPathChip(u);
    }

    function _extract(s, regex, out, transform) {
        return s.replace(regex, function (m, g1) {
            var kept = transform ? transform(m, g1) : m;
            out.push(kept);
            return '\u0000' + (out.length - 1) + '\u0000';
        });
    }

    function _restore(s, out) {
        return s.replace(/\u0000(\d+)\u0000/g, function (_, i) { return out[Number(i)]; });
    }

    var MENTION_RE = /@([A-Za-z0-9_.-]{2,32})\b/g;

    function _mentionify(s) {
        var selfLower = String(state.selfName || '').toLowerCase();
        return s.replace(MENTION_RE, function (m, name) {
            var me = selfLower && name.toLowerCase() === selfLower;
            return '<span class="chat-mention' + (me ? ' chat-mention--self' : '') +
                '" data-chat-user="' + name + '">@' + name + '</span>';
        });
    }

    function mentionsMe(text) {
        if (!state.selfName) return false;
        var re = new RegExp('@' + String(state.selfName).replace(/[.*+?^${}()|[\]\\]/g, '\\$&') +
            '(?![A-Za-z0-9_.-])', 'i');
        return re.test(String(text || ''));
    }

    function _preclean(text) {
        // strip literal NULs so crafted input can never touch the sentinel space
        return String(text == null ? '' : text).replace(/\u0000/g, '');
    }

    function renderPlain(text) {
        // non-envelope messages (other clients): escaped + clickable links only
        var hold = [];
        var s = _extract(esc(_preclean(text)), URL_RE, hold, function (m) {
            var u = _trimUrl(m);
            return _linkWithEmbeds(u) + m.slice(u.length);
        });
        s = _mentionify(s);
        var jumbo = _isJumboji(text);
        s = s.replace(/:([a-z0-9_+-]+):/g, function (m, name) {
            if (ANIMATED_EMOJI[name]) {
                return _animEmojiImg(name, jumbo ? 'chat-anim-emoji--jumbo' : '');
            }
            if (EMOJI[name]) {
                return jumbo ? '<span class="chat-unicode-jumbo">' + EMOJI[name] + '</span>' : EMOJI[name];
            }
            return m;
        });
        if (jumbo) {
            try {
                s = s.replace(/(\p{Extended_Pictographic}|\p{Emoji_Presentation}|\u200d|[\uFE0E\uFE0F])+/gu, function (m) {
                    return '<span class="chat-unicode-jumbo">' + m + '</span>';
                });
            } catch (e) {}
        }
        return _restore(s, hold).replace(/\n/g, '<br>');
    }

    function _hostOf(u) {
        var m = u.match(/^https?:\/\/([^\/?#\s]+)/i);
        return m ? m[1] : '';
    }

    function renderRich(text) {
        var hold = [];
        var s = esc(_preclean(text));
        // 1) protect literal regions from markdown mangling: code BLOCKS first
        //    (their newlines survive inside <pre> because placeholders skip the
        //    later \n→<br> pass), then inline code, then masked links + URLs
        s = _extract(s, /```\n?([\s\S]+?)\n?```/g, hold, function (_, c) {
            return '<pre class="chat-codeblock">' + c + '</pre>';
        });
        s = _extract(s, /`([^`\n]+)`/g, hold, function (_, c) {
            return '<code class="chat-code">' + c + '</code>';
        });
        // [label](url) masked links — with the real domain disclosed right
        // after the label, so a masked link can't impersonate another site
        s = _extract(s, /\[([^\]\n]{1,80})\]\((https?:\/\/[^\s)]+)\)/g, hold, function (m) {
            var mm = m.match(/^\[([^\]]+)\]\((.+)\)$/);
            var label = mm[1], url = mm[2];
            var info = _classifyUrl(url);
            return '<a class="chat-link ' + info.cls + '" href="' + url + '" target="_blank" rel="noopener noreferrer">' +
                label + '</a><span class="chat-link-domain">(' + _hostOf(url) + ')</span>';
        });
        s = _extract(s, URL_RE, hold, function (m) {
            var u = _trimUrl(m);
            return _linkWithEmbeds(u) + m.slice(u.length);
        });
        // 1b) bare ss:// short links (envelope-only grammar):
        //     ss://artist/<source>/<id> · ss://movie/<tmdb> · ss://show/<tmdb>
        s = _extract(s, /ss:\/\/(artist\/[a-z0-9_-]{1,32}\/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}|(?:movie|show)\/\d{1,10})\b/g,
            hold, function (_, g1) {
                if (g1.indexOf('artist/') === 0) {
                    return _ssChip('/artist-detail/' + g1.slice(7), '🎵 open artist');
                }
                var kind = g1.split('/')[0];
                return _ssChip('/video-detail/tmdb/' + g1,
                    kind === 'movie' ? '🎬 open movie' : '📺 open show');
            });
        // 2) markdown subset (on escaped text — tags below are OURS, not input's)
        s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
        s = s.replace(/__([^_\n]+)__/g, '<u>$1</u>');
        s = s.replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
        s = s.replace(/~~([^~\n]+)~~/g, '<s>$1</s>');
        s = s.replace(/\|\|([^|\n]+)\|\|/g,
            '<span class="chat-spoiler" data-chat-spoiler title="Spoiler — click to reveal">$1</span>');
        // 3) emoji shortcodes + @mentions
        var jumbo = _isJumboji(text);
        s = s.replace(/:([a-z0-9_+-]+):/g, function (m, name) {
            if (ANIMATED_EMOJI[name]) {
                return _animEmojiImg(name, jumbo ? 'chat-anim-emoji--jumbo' : '');
            }
            if (EMOJI[name]) {
                return jumbo ? '<span class="chat-unicode-jumbo">' + EMOJI[name] + '</span>' : EMOJI[name];
            }
            return m;
        });
        if (jumbo) {
            try {
                s = s.replace(/(\p{Extended_Pictographic}|\p{Emoji_Presentation}|\u200d|[\uFE0E\uFE0F])+/gu, function (m) {
                    return '<span class="chat-unicode-jumbo">' + m + '</span>';
                });
            } catch (e) {}
        }
        s = _mentionify(s);
        // 4) line-level blocks: headings, quotes, bullets ('>' is &gt; here)
        s = s.split('\n').map(function (line) {
            if (line.indexOf('### ') === 0) return '<span class="chat-h3">' + line.slice(4) + '</span>';
            if (line.indexOf('## ') === 0) return '<span class="chat-h2">' + line.slice(3) + '</span>';
            if (line.indexOf('# ') === 0) return '<span class="chat-h1">' + line.slice(2) + '</span>';
            if (line.indexOf('&gt; ') === 0) return '<span class="chat-quote">' + line.slice(5) + '</span>';
            if (line.indexOf('- ') === 0) return '<span class="chat-li">•&nbsp;' + line.slice(2) + '</span>';
            return line;
        }).join('\n');
        return _restore(s.replace(/\n/g, '<br>'), hold);
    }

    // ── data ─────────────────────────────────────────────────────────────────
    function getJSON(url) {
        return fetch(url, { headers: { 'Accept': 'application/json' } })
            .then(function (r) {
                return r.json().catch(function () { return {}; }).then(function (body) {
                    return { ok: r.ok, status: r.status, body: body };
                });
            });
    }

    function postJSON(url, payload) {
        return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify(payload) })
            .then(function (r) {
                return r.json().catch(function () { return {}; }).then(function (body) {
                    return { ok: r.ok, status: r.status, body: body };
                });
            }).catch(function () {
                return { ok: false, status: 0, body: { error: 'Could not reach SoulSync. Your message was not confirmed; check the conversation before trying again.' } };
            });
    }

    // chat.js guards every showToast call (it can load without downloads.js,
    // which defines it) — 45 places do this. One helper rather than a 46th
    // hand-rolled guard.
    function _ovToast(msg, kind) {
        if (typeof showToast === 'function') showToast(msg, kind);
    }

    // Definitions of the templates currently on screen, so the Add button can
    // carry a short key instead of a few KB of JSON in an attribute.
    var _overlayShares = { n: 0, map: {}, order: [] };
    var OVERLAY_SHARE_KEEP = 40;

    function _rememberOverlayShare(share) {
        var key = 'ov' + (_overlayShares.n++);
        _overlayShares.map[key] = share;
        _overlayShares.order.push(key);
        // Bounded on purpose. Each definition is a few KB and a busy room would
        // otherwise hold every template ever scrolled past for the life of the
        // tab. Forty covers everything on screen and then some.
        while (_overlayShares.order.length > OVERLAY_SHARE_KEEP) {
            delete _overlayShares.map[_overlayShares.order.shift()];
        }
        return key;
    }

    // Adopt a template someone shared. The definition is already on the
    // message (it rode the envelope), so this is one POST and no fetching.
    function _adoptSharedOverlay(btn) {
        var o = _overlayShares.map[btn.getAttribute('data-chat-overlay-add')];
        if (!o || !o.d) { _ovToast('That template is no longer on screen', 'error'); return; }
        btn.disabled = true;
        var was = btn.textContent;
        btn.textContent = 'Adding\u2026';
        fetch('/api/video/overlays/templates/from-share', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
            body: JSON.stringify({ name: o.n, definition: o.d })
        })
            .then(function (r) { return r.json(); })
            .then(function (d) {
                if (!d || !d.ok) {
                    btn.disabled = false; btn.textContent = was;
                    _ovToast((d && d.error) || 'Could not add that template', 'error');
                    return;
                }
                btn.textContent = '\u2713 added';
                var miss = (d.missing_assets || []).length;
                // The missing half is said AFTER the success, not instead of
                // it: the template really was added, it just has holes the
                // sender has to send you separately.
                _ovToast(miss
                    ? 'Added "' + d.name + '" \u2014 ' + miss +
                      (miss === 1 ? ' image is' : ' images are') +
                      ' missing, ask the sender for them'
                    : 'Added "' + d.name + '" to your overlays',
                    miss ? 'info' : 'success');
            })
            .catch(function () {
                btn.disabled = false; btn.textContent = was;
                _ovToast('Could not add that template', 'error');
            });
    }

    // ── shared overlay template (envelope 'o') ──────────────────────────
    //
    // A design, not a link: the whole template rides the message, so the card
    // can say what it IS before anyone commits to adopting it — how many layers,
    // and crucially how many images it depends on that this install does not
    // have. Those refs are content-addressed (asset://<sha1>), so an image you
    // already uploaded resolves for free and anything else is named exactly.
    function _overlayCardHtml(m) {
        var o = m.overlay || {};
        var layers = Number(o.layers || 0);
        var assets = (o.assets || []).length;
        // The definition is far too large for a data- attribute, so it goes in
        // a render-scoped registry and only the KEY rides the button. The file
        // card can put its whole payload (a url) on the element; a template
        // cannot, and inventing a lookup that does not exist is how the last
        // card like this ended up doing nothing when clicked.
        var key = _rememberOverlayShare({ n: o.n, d: o.d });
        return '<div class="chat-overlay-card">' +
            '<span class="chat-overlay-icon">\u25F0</span>' +
            '<span class="chat-overlay-meta">' +
                '<b class="chat-overlay-name">' + esc(o.n || 'Overlay template') + '</b>' +
                '<span class="chat-overlay-sub">Overlay template \u00b7 ' +
                    layers + (layers === 1 ? ' layer' : ' layers') + '</span>' +
                // Said up front, not after the click: adopting a template whose
                // art you lack leaves layers that paint nothing, and finding
                // that out afterwards feels like a broken import.
                (assets ? '<span class="chat-overlay-warn">Needs ' + assets +
                          (assets === 1 ? ' image' : ' images') +
                          ' you may not have</span>' : '') +
            '</span>' +
            '<button type="button" class="chat-embed-chip chat-overlay-add" ' +
                'data-chat-overlay-add="' + key + '">\u2795 add to my overlays</button>' +
        '</div>';
    }

    // ── shared file card (filepost.dev links dressed by envelope 'f' or detected in plain text) ────
    var _AUDIO_EXT = /\.(flac|mp3|m4a|ogg|opus|wav|aiff?)$/i;
    var _VIDEO_EXT = /\.(mp4|mkv|webm|mov)$/i;
    var _IMAGE_EXT = /\.(jpe?g|png|gif|webp)$/i;

    function _extractFileFromText(text) {
        if (window.ChatProtocol && typeof window.ChatProtocol.extractFileFromText === 'function') {
            return window.ChatProtocol.extractFileFromText(text);
        }
        if (!text || typeof text !== 'string') return null;
        var trimmed = text.trim();
        var m = trimmed.match(/https?:\/\/(?:[a-z0-9-]+\.)?filepost\.dev\/[^\s]+/i);
        if (!m) {
            m = trimmed.match(/https?:\/\/[^\s]+?\.(?:flac|mp3|m4a|ogg|opus|wav|aiff?|mp4|mkv|webm|mov)(?:\?[^\s]*)?/i);
        }
        if (!m) return null;
        var url = m[0];
        var textLead = '';
        var name = '';
        var colonMatch = trimmed.match(/^([^:\n]+):\s*(https?:\/\/[^\s]+)$/);
        if (colonMatch) {
            var lead = colonMatch[1].trim();
            if (/\.(flac|mp3|m4a|ogg|opus|wav|aiff?|mp4|mkv|webm|mov|jpe?g|png|gif|webp|zip|tar|gz|pdf|txt)$/i.test(lead)) {
                name = lead;
            } else {
                textLead = lead;
            }
        } else if (trimmed !== url) {
            textLead = trimmed.replace(url, '').replace(/^[:\s-]+|[:\s-]+$/g, '').trim();
        }
        if (!name) {
            var cleanUrl = url.split('?')[0].split('#')[0];
            var parts = cleanUrl.split('/');
            var last = parts[parts.length - 1];
            if (last && last.indexOf('.') !== -1) {
                try { name = decodeURIComponent(last); } catch (e) { name = last; }
            } else {
                name = 'shared-file';
            }
        }
        var mime = '';
        if (_AUDIO_EXT.test(name)) {
            var ext = name.split('.').pop().toLowerCase();
            mime = 'audio/' + (ext === 'mp3' ? 'mpeg' : ext);
        } else if (_VIDEO_EXT.test(name)) {
            var vext = name.split('.').pop().toLowerCase();
            mime = 'video/' + vext;
        } else if (_IMAGE_EXT.test(name)) {
            var iext = name.split('.').pop().toLowerCase();
            mime = 'image/' + (iext === 'jpg' ? 'jpeg' : iext);
        }
        return { n: name, m: mime, url: url, textLead: textLead };
    }

    function _fileCardHtml(m, fileOverride) {
        var f = fileOverride || m.file || {};
        var rawUrl = String(f.url || m.message || '').trim();
        var url = rawUrl;
        var urlMatch = rawUrl.match(/https?:\/\/[^\s]+/i);
        if (urlMatch) url = urlMatch[0];
        var name = String(f.n || 'file');
        var mime = String(f.m || '');
        var isAudio = mime.indexOf('audio/') === 0 || _AUDIO_EXT.test(name);
        var isVideo = mime.indexOf('video/') === 0 || _VIDEO_EXT.test(name);
        var isImage = mime.indexOf('image/') === 0 || _IMAGE_EXT.test(name);
        if (!/^https:\/\//i.test(url)) {
            // hostile envelope: card metadata on a non-https 'link' — render
            // as plain text instead of a clickable trap
            return m.rich ? renderRich(m.message) : renderPlain(m.message);
        }

        var ext = '';
        if (name.lastIndexOf('.') !== -1) {
            ext = name.slice(name.lastIndexOf('.') + 1).toLowerCase();
        }

        var cardModifier = isAudio ? 'chat-file-card--audio' : isVideo ? 'chat-file-card--video' : isImage ? 'chat-file-card--image' : 'chat-file-card--generic';

        // Header badges
        var tagHtml = isAudio
            ? '<span class="chat-file-tag"><span class="chat-file-eq"><i></i><i></i><i></i></span> AUDIO</span>'
            : isVideo
                ? '<span class="chat-file-tag">🎬 VIDEO</span>'
                : isImage
                    ? '<span class="chat-file-tag">🖼 IMAGE</span>'
                    : '<span class="chat-file-tag">📁 FILE</span>';

        var typeLabel = ext ? ext.toUpperCase() : (isAudio ? 'AUDIO' : isVideo ? 'VIDEO' : isImage ? 'IMAGE' : 'FILE');
        var typePill = '<span class="chat-file-type-pill">' + esc(typeLabel) + '</span>';
        var sizePill = f.s ? '<span class="chat-file-size-pill">' + esc(_fmtBytes(f.s)) + '</span>' : '';
        var srcPill = '<span class="chat-file-src-pill">FILEPOST.DEV</span>';

        // Body & preview
        var bodyThumbHtml = '';
        var subDesc = isAudio
            ? 'Streamable audio file'
            : isVideo
                ? 'Streamable video'
                : isImage
                    ? 'Shared image'
                    : 'Shared file';

        if (isAudio) {
            bodyThumbHtml = '<div class="chat-file-thumb chat-file-thumb--audio">' +
                '<span class="chat-file-thumb-icon">🎵</span>' +
                '<div class="chat-file-eq chat-file-eq--disc"><i></i><i></i><i></i><i></i></div>' +
                '</div>';
        } else if (isVideo) {
            bodyThumbHtml = '<div class="chat-file-thumb chat-file-thumb--video">' +
                '<span class="chat-file-thumb-icon">🎬</span>' +
                '</div>';
        } else if (isImage) {
            bodyThumbHtml = '<div class="chat-file-thumb chat-file-thumb--img" data-chat-file-toggle-expand title="Click to toggle expanded preview">' +
                '<img class="chat-file-thumb-img" src="' + attr(url) + '" alt="' + attr(name) + '">' +
                '<span class="chat-file-thumb-expand-icon">🔍</span>' +
                '</div>';
        } else {
            bodyThumbHtml = '<div class="chat-file-thumb chat-file-thumb--generic">' +
                '<span class="chat-file-thumb-icon">📄</span>' +
                '</div>';
        }

        var metaHtml = '<div class="chat-file-meta">' +
            '<div class="chat-file-name" title="' + attr(name) + '">' + esc(name) + '</div>' +
            '<div class="chat-file-sub">' + esc(subDesc) + (f.s ? ' · ' + esc(_fmtBytes(f.s)) : '') + '</div>' +
            '</div>';

        // Expanded preview for images (minified/collapsed by default)
        var expandedPreviewHtml = '';
        if (isImage) {
            expandedPreviewHtml = '<div class="chat-file-expanded-preview" hidden>' +
                '<div class="chat-file-img-wrap" data-chat-file-lightbox="' + attr(url) + '" data-chat-file-title="' + attr(name) + '" title="Click to view full image in Lightbox">' +
                '<img class="chat-file-img-thumb" src="' + attr(url) + '" alt="' + attr(name) + '" loading="lazy">' +
                '<span class="chat-file-img-zoom-hint">🔍 View Fullscreen</span>' +
                '</div>' +
                '</div>';
        }

        // Action buttons
        var actionsHtml = '<div class="chat-file-actions">';
        if (isAudio) {
            actionsHtml += '<button type="button" class="chat-card-btn chat-card-btn--primary" data-chat-file-audio="' + attr(url) + '" title="Preview audio">▶ Preview</button>' +
                '<button type="button" class="chat-card-btn chat-card-btn--success chat-card-btn--glow chat-file-save" ' +
                    'data-chat-file-save="' + attr(url) + '" data-chat-file-name="' + attr(name) + '" data-chat-file-mime="' + attr(mime) + '" title="Save to SoulSync Library">➕ Save to Library</button>' +
                '<a class="chat-card-btn chat-card-btn--accent" href="' + attr(url) + '" target="_blank" rel="noopener noreferrer" download title="Download file">⬇ Download</a>' +
                '<button type="button" class="chat-card-btn" data-chat-copy-url="' + attr(url) + '" title="Copy direct link">📋 Copy Link</button>';
        } else if (isVideo) {
            actionsHtml += '<button type="button" class="chat-card-btn chat-card-btn--primary" data-chat-file-video="' + attr(url) + '" title="Watch video">▶ Play Video</button>' +
                '<a class="chat-card-btn chat-card-btn--accent" href="' + attr(url) + '" target="_blank" rel="noopener noreferrer" download title="Download file">⬇ Download</a>' +
                '<button type="button" class="chat-card-btn" data-chat-copy-url="' + attr(url) + '" title="Copy direct link">📋 Copy Link</button>';
        } else if (isImage) {
            actionsHtml += '<button type="button" class="chat-card-btn chat-card-btn--primary" data-chat-file-toggle-expand title="Expand preview inline">🖼 Expand Preview</button>' +
                '<button type="button" class="chat-card-btn" data-chat-file-lightbox="' + attr(url) + '" data-chat-file-title="' + attr(name) + '" title="View in Lightbox">🔍 Fullscreen</button>' +
                '<a class="chat-card-btn chat-card-btn--accent" href="' + attr(url) + '" target="_blank" rel="noopener noreferrer" download title="Download image">⬇ Download</a>' +
                '<button type="button" class="chat-card-btn" data-chat-copy-url="' + attr(url) + '" title="Copy direct link">📋 Copy Link</button>';
        } else {
            actionsHtml += '<a class="chat-card-btn chat-card-btn--primary" href="' + attr(url) + '" target="_blank" rel="noopener noreferrer" download title="Download file">⬇ Download File</a>' +
                '<button type="button" class="chat-card-btn" data-chat-copy-url="' + attr(url) + '" title="Copy direct link">📋 Copy Link</button>';
        }
        actionsHtml += '</div>';

        var card = '<div class="chat-file-card ' + cardModifier + '">' +
            '<div class="chat-file-header">' +
                tagHtml +
                typePill +
                sizePill +
                srcPill +
            '</div>' +
            '<div class="chat-file-body">' +
                bodyThumbHtml +
                metaHtml +
            '</div>' +
            expandedPreviewHtml +
            actionsHtml +
            '<div class="chat-file-slot"></div>' +
            '</div>';

        var textLead = f.textLead || '';
        if (!textLead && m.message && m.message !== url) {
            var extracted = _extractFileFromText(m.message);
            if (extracted && extracted.textLead) textLead = extracted.textLead;
        }
        if (textLead) {
            var leadHtml = m.rich ? renderRich(textLead) : renderPlain(textLead);
            return '<div class="chat-file-lead">' + leadHtml + '</div>' + card;
        }
        return card;
    }

    // ── Now Playing & Wanted / ISO Cards ────────────────────────────────────
    function _extractNpFromText(text) {
        if (!text || typeof text !== 'string') return null;
        var m = text.match(/🎵\s*Now Playing:\s*([^\-]+?)\s*-\s*([^(]+?)(?:\s*\(([^)]+)\))?$/i);
        if (!m) return null;
        return { a: m[1].trim(), t: m[2].trim(), al: (m[3] || '').trim(), src: 'shared' };
    }

    function _extractWantFromText(text) {
        if (!text || typeof text !== 'string') return null;
        var m = text.match(/🔍\s*In Search Of:\s*(?:\[(ALBUM|TRACK|EP|SINGLE)\]\s*)?([^\-]+?)\s*-\s*([^(]+?)(?:\s*\(([^)]+)\))?$/i);
        if (!m) return null;
        var ty = (m[1] || 'album').toLowerCase();
        return { a: m[2].trim(), t: m[3].trim(), y: (m[4] || '').trim(), ty: ty, src: 'shared' };
    }

    var _npArtCache = {};
    var _npArtPending = {};

    function _scheduleNpArtProbe(title, artist, isAlbum) {
        if (!title && !artist) return;
        var key = (artist || '').toLowerCase().trim() + '|||' + (title || '').toLowerCase().trim();
        if (key in _npArtCache || _npArtPending[key]) return;
        _npArtPending[key] = true;

        var qStr = (artist && artist !== 'Unknown Artist' ? artist + ' ' : '') + (title && title !== 'Unknown Track' ? title : '');
        qStr = qStr.trim();
        if (!qStr) {
            delete _npArtPending[key];
            return;
        }

        fetch('/api/enhanced-search', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ query: qStr })
        })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
            delete _npArtPending[key];
            if (!data) return;
            var trs = data.tracks || data.spotify_tracks || [];
            var als = data.albums || data.spotify_albums || [];
            var candidates = isAlbum ? als.concat(trs) : trs.concat(als);
            var hit = candidates.find(function (c) {
                return c && (c.image_url || (c.images && c.images[0] && (typeof c.images[0] === 'string' ? c.images[0] : c.images[0].url)));
            }) || candidates[0];

            if (hit) {
                var imgUrl = hit.image_url || (hit.images && hit.images[0] && (typeof hit.images[0] === 'string' ? hit.images[0] : hit.images[0].url)) || '';
                if (imgUrl) {
                    _npArtCache[key] = imgUrl;
                    _applyNpArtToDom(key, imgUrl, hit);
                }
            }
        })
        .catch(function () {
            delete _npArtPending[key];
        });
    }

    function _applyNpArtToDom(key, imgUrl, hit) {
        document.querySelectorAll('.chat-np-card').forEach(function (card) {
            var cTitle = (card.getAttribute('data-np-title') || '').toLowerCase().trim();
            var cArtist = (card.getAttribute('data-np-artist') || '').toLowerCase().trim();
            var cKey = cArtist + '|||' + cTitle;
            if (cKey === key) {
                card.setAttribute('data-np-img', imgUrl);
                var ph = card.querySelector('.chat-np-thumb--ph');
                if (ph) {
                    var img = document.createElement('img');
                    img.className = 'chat-np-thumb';
                    img.src = imgUrl;
                    img.alt = '';
                    img.loading = 'lazy';
                    ph.replaceWith(img);
                }
            }
        });
        document.querySelectorAll('.chat-wanted-card').forEach(function (card) {
            var cTitle = (card.getAttribute('data-wanted-title') || '').toLowerCase().trim();
            var cArtist = (card.getAttribute('data-wanted-artist') || '').toLowerCase().trim();
            var cKey = cArtist + '|||' + cTitle;
            if (cKey === key) {
                card.setAttribute('data-wanted-img', imgUrl);
                if (hit) {
                    if (hit.id && !card.getAttribute('data-wanted-id')) card.setAttribute('data-wanted-id', hit.id);
                    if (hit.source && (!card.getAttribute('data-wanted-src') || card.getAttribute('data-wanted-src') === 'shared')) {
                        card.setAttribute('data-wanted-src', hit.source);
                    }
                    if (hit.album && !card.getAttribute('data-wanted-album')) card.setAttribute('data-wanted-album', hit.album);
                }
                var ph = card.querySelector('.chat-wanted-thumb--ph');
                if (ph) {
                    var img = document.createElement('img');
                    img.className = 'chat-wanted-thumb';
                    img.src = imgUrl;
                    img.alt = '';
                    img.loading = 'lazy';
                    ph.replaceWith(img);
                }
            }
        });
    }

    function _nowPlayingCardHtml(m, npOverride) {
        var np = npOverride || m.np || _extractNpFromText(m.message);
        if (!np) return m.rich ? renderRich(m.message) : renderPlain(m.message);
        var t = esc(np.t || 'Unknown Track');
        var a = esc(np.a || 'Unknown Artist');
        var al = esc(np.al || '');
        var src = esc((np.src || 'MUSIC').toUpperCase());
        var br = np.br ? '<span class="chat-np-badge chat-np-badge--br">' + esc(np.br) + 'k</span>' : '';
        var durBadge = '';
        if (np.dur && Number(np.dur) > 0) {
            var rawD = Number(np.dur);
            var secTotal = Math.round(rawD > 1000 ? rawD / 1000 : rawD);
            var dMin = Math.floor(secTotal / 60);
            var dSec = Math.floor(secTotal % 60);
            durBadge = '<span class="chat-np-badge chat-np-badge--dur">' + dMin + ':' + (dSec < 10 ? '0' : '') + dSec + '</span>';
        }

        var probeKey = (np.a || '').toLowerCase().trim() + '|||' + (np.t || '').toLowerCase().trim();
        var resolvedImg = np.img || _npArtCache[probeKey] || '';
        var img = (resolvedImg && (/^https?:\/\//.test(resolvedImg) || /^\/api\//.test(resolvedImg)))
            ? '<img class="chat-np-thumb" src="' + attr(resolvedImg) + '" alt="" loading="lazy">'
            : '<div class="chat-np-thumb chat-np-thumb--ph">🎵</div>';
        if (!resolvedImg && (np.t || np.a)) {
            _scheduleNpArtProbe(np.t, np.a);
        }

        return '<div class="chat-np-card" data-np-title="' + attr(np.t) + '" data-np-artist="' + attr(np.a) + '" data-np-album="' + attr(np.al || '') + '" data-np-id="' + attr(np.id || '') + '" data-np-src="' + attr(np.src || '') + '" data-np-dur="' + attr(np.dur || 0) + '" data-np-img="' + attr(resolvedImg || np.img || '') + '" data-np-type="track">' +
            '<div class="chat-np-header">' +
                '<span class="chat-np-tag"><span class="chat-np-eq"><i></i><i></i><i></i></span> NOW PLAYING</span>' +
                '<span class="chat-np-src-pill">' + src + '</span>' +
                br +
                durBadge +
            '</div>' +
            '<div class="chat-np-body">' +
                img +
                '<div class="chat-np-meta">' +
                    '<div class="chat-np-title" title="' + attr(np.t) + '">' + t + '</div>' +
                    '<div class="chat-np-artist" title="' + attr(np.a) + '">' + a + '</div>' +
                    (al ? '<div class="chat-np-album" title="' + attr(np.al) + '">' + al + '</div>' : '') +
                '</div>' +
            '</div>' +
            '<div class="chat-np-actions">' +
                '<button type="button" class="chat-card-btn chat-card-btn--primary" data-chat-card-stream title="Preview audio stream">▶ Preview</button>' +
                '<button type="button" class="chat-card-btn chat-card-btn--accent" data-chat-card-dl title="Open Download Tracks modal">📥 Download</button>' +
                '<button type="button" class="chat-card-btn chat-card-btn--wishlist" data-chat-card-wishlist title="Add to your Wishlist">➕ Wishlist</button>' +
                '<button type="button" class="chat-card-btn" data-chat-card-artist title="Go to ' + attr(np.a) + ' artist page">👤 Artist</button>' +
                '<button type="button" class="chat-card-btn" data-chat-card-search title="Search SoulSync for this release">🔍 Search</button>' +
            '</div>' +
        '</div>';
    }

    var _wantedPresenceCache = {};
    var _wantedPresencePending = {};

    function _scheduleWantedPresenceProbe(w) {
        var key = (w.a || '').toLowerCase().trim() + '|||' + (w.t || '').toLowerCase().trim();
        if (key in _wantedPresenceCache || _wantedPresencePending[key]) return;
        _wantedPresencePending[key] = true;

        var reqData = {
            albums: (w.ty === 'album' || w.ty === 'ep') ? [{ title: w.t, artist: w.a }] : [],
            tracks: (w.ty === 'track' || w.ty === 'single') ? [{ name: w.t, artist: w.a, album: w.al || '' }] : []
        };
        if (!reqData.albums.length && !reqData.tracks.length) {
            reqData.albums = [{ title: w.t, artist: w.a }];
        }

        fetch('/api/enhanced-search/library-check', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(reqData)
        })
        .then(function (r) { return r.json(); })
        .then(function (data) {
            delete _wantedPresencePending[key];
            var owned = false;
            if (data && data.albums && data.albums[0] === true) owned = true;
            if (data && data.tracks && data.tracks[0] && data.tracks[0].in_library === true) owned = true;
            _wantedPresenceCache[key] = owned;
            document.querySelectorAll('[data-chat-wanted-probe="' + attr(key) + '"]').forEach(function (el) {
                el.className = 'chat-wanted-badge ' + (owned ? 'chat-wanted-badge--owned' : 'chat-wanted-badge--miss');
                el.textContent = owned ? '✓ In Your Library' : 'Not in library';
                if (owned) {
                    var card = el.closest('.chat-wanted-card');
                    if (card) {
                        var btn = card.querySelector('[data-chat-wanted-have]');
                        if (btn) btn.classList.add('chat-card-btn--glow');
                        var sBtn = card.querySelector('[data-chat-wanted-share]');
                        if (sBtn) sBtn.classList.add('chat-card-btn--glow');
                    }
                }
            });
        })
        .catch(function () { delete _wantedPresencePending[key]; });
    }

    function _wantedCardHtml(m, wantOverride) {
        var w = wantOverride || m.want || _extractWantFromText(m.message);
        if (!w) return m.rich ? renderRich(m.message) : renderPlain(m.message);
        var t = esc(w.t || 'Unknown Title');
        var a = esc(w.a || 'Unknown Artist');
        var ty = esc((w.ty || 'album').toUpperCase());
        var y = w.y ? esc(w.y) : '';
        var src = esc(w.src || '');
        var requester = m.username || 'user';
        var isMe = (m.username === state.selfName || m.self === true || requester === 'you');

        var cacheKey = (w.a || '').toLowerCase().trim() + '|||' + (w.t || '').toLowerCase().trim();
        var inLib = _wantedPresenceCache[cacheKey];

        var probeKey = (w.a || '').toLowerCase().trim() + '|||' + (w.t || '').toLowerCase().trim();
        var resolvedImg = w.img || _npArtCache[probeKey] || '';
        var img = (resolvedImg && (/^https?:\/\//.test(resolvedImg) || /^\/api\//.test(resolvedImg)))
            ? '<img class="chat-wanted-thumb" src="' + attr(resolvedImg) + '" alt="" loading="lazy">'
            : '<div class="chat-wanted-thumb chat-wanted-thumb--ph">💿</div>';
        if (!resolvedImg && (w.t || w.a)) {
            _scheduleNpArtProbe(w.t, w.a, (w.ty === 'album' || w.ty === 'ep'));
        }

        var statusChip = '';
        if (inLib === true) {
            statusChip = '<span class="chat-wanted-badge chat-wanted-badge--owned">✓ In Your Library</span>';
        } else if (inLib === false) {
            statusChip = '<span class="chat-wanted-badge chat-wanted-badge--miss">Not in library</span>';
        } else {
            statusChip = '<span class="chat-wanted-badge chat-wanted-badge--checking" data-chat-wanted-probe="' + attr(cacheKey) + '">Checking library…</span>';
            _scheduleWantedPresenceProbe(w);
        }

        var shareBtn = '';
        var haveBtn = '';
        if (!isMe) {
            shareBtn = '<button type="button" class="chat-card-btn chat-card-btn--share' + (inLib === true ? ' chat-card-btn--glow' : '') + '" ' +
                'data-chat-wanted-share data-wanted-user="' + attr(requester) + '" data-wanted-title="' + attr(w.t) + '" data-wanted-artist="' + attr(w.a) + '" ' +
                'title="Share your local copy directly with @' + attr(requester) + ' so they can download it!">' +
                '⚡ Share Now</button>';
            haveBtn = '<button type="button" class="chat-card-btn chat-card-btn--success' + (inLib === true ? ' chat-card-btn--glow' : '') + '" ' +
                'data-chat-wanted-have data-wanted-user="' + attr(requester) + '" data-wanted-title="' + attr(w.t) + '" data-wanted-artist="' + attr(w.a) + '" ' +
                'title="Send @' + attr(requester) + ' a direct message">' +
                '💬 Message</button>';
        }

        var pBadge = '';
        var normT = (w.t || '').toLowerCase().trim();
        (state.protocolLog || []).forEach(function (ev) {
            if (!ev || !ev.p) return;
            var pt = (ev.p.t || '').toLowerCase().trim();
            if (pt && (pt === normT || pt.indexOf(normT) !== -1 || normT.indexOf(pt) !== -1)) {
                if (ev.p.k === 'want.accept') {
                    pBadge = '<span class="chat-wanted-badge chat-wanted-badge--fulfilled" title="Fulfilled by @' + attr(ev.p.to || ev.username) + '">✓ Fulfilled by @' + esc(ev.p.to || ev.username) + '</span>';
                } else if (ev.p.k === 'want.share' && !pBadge) {
                    pBadge = '<span class="chat-wanted-badge chat-wanted-badge--shared" title="Offered by @' + attr(ev.username) + '">⚡ Offered by @' + esc(ev.username) + '</span>';
                }
            }
        });

        var arImg = w.ar_img || _npArtCache['artist|||' + (w.a || '').toLowerCase().trim()] || '';
        return '<div class="chat-wanted-card" ' +
            'data-wanted-title="' + attr(w.t) + '" ' +
            'data-wanted-artist="' + attr(w.a) + '" ' +
            'data-wanted-album="' + attr(w.al || '') + '" ' +
            'data-wanted-type="' + attr(w.ty || 'album') + '" ' +
            'data-wanted-id="' + attr(w.id || '') + '" ' +
            'data-wanted-src="' + attr(w.src || '') + '" ' +
            'data-wanted-img="' + attr(resolvedImg || w.img || '') + '" ' +
            'data-wanted-artist-id="' + attr(w.ar_id || '') + '" ' +
            'data-wanted-artist-img="' + attr(arImg) + '" ' +
            'data-wanted-album-id="' + attr(w.al_id || '') + '" ' +
            'data-wanted-total-tracks="' + attr(w.tot || 0) + '" ' +
            'data-wanted-track-number="' + attr(w.tn || 0) + '" ' +
            'data-wanted-disc-number="' + attr(w.disc || 0) + '" ' +
            'data-wanted-year="' + attr(w.y || '') + '" ' +
            'data-wanted-dur="' + attr(w.dur || 0) + '" ' +
            'data-wanted-key="' + attr(cacheKey) + '">' +
            '<div class="chat-wanted-header">' +
                '<span class="chat-wanted-tag">🔍 IN SEARCH OF</span>' +
                '<span class="chat-wanted-type-pill">' + ty + '</span>' +
                (src ? '<span class="chat-wanted-src-pill">' + src.toUpperCase() + '</span>' : '') +
                statusChip +
                pBadge +
            '</div>' +
            '<div class="chat-wanted-body">' +
                img +
                '<div class="chat-wanted-meta">' +
                    '<div class="chat-wanted-title" title="' + attr(w.t) + '">' + t + '</div>' +
                    '<div class="chat-wanted-artist" title="' + attr(w.a) + '">' +
                        (arImg ? '<img class="chat-wanted-artist-avatar" src="' + attr(arImg) + '" alt="" loading="lazy">' : '') +
                        '<span>' + a + '</span>' + (y ? ' <span class="chat-wanted-year">(' + y + ')</span>' : '') +
                    '</div>' +
                    '<div class="chat-wanted-req">Requested by <b>@' + esc(requester) + '</b></div>' +
                '</div>' +
            '</div>' +
            '<div class="chat-wanted-actions">' +
                shareBtn +
                haveBtn +
                '<button type="button" class="chat-card-btn chat-card-btn--accent" data-chat-card-dl title="Open Download Tracks modal">📥 Download</button>' +
                '<button type="button" class="chat-card-btn chat-card-btn--wishlist" data-chat-wanted-wishlist title="Add to your Wishlist">➕ Wishlist</button>' +
                '<button type="button" class="chat-card-btn" data-chat-card-artist title="Go to ' + attr(w.a) + ' artist page">👤 Artist</button>' +
                '<button type="button" class="chat-card-btn" data-chat-card-search title="Search SoulSync for this release">🔍 Search</button>' +
            '</div>' +
        '</div>';
    }

    // the music cards' buttons (now playing + wanted): stream, download,
    // artist, search, wishlist. one place for both pages: chat.js's click
    // handler and the React chat page (ChatPage.musicCardAction) call it.
    // the wanted share/have offers stay in the handler (they use this page's modals).
    function _musicCardAction(target) {
        if (!target || !target.closest) return false;
        var t;
        t = target.closest('[data-chat-card-stream]');
        if (t) {
            var c1 = t.closest('.chat-np-card');
            if (c1) {
                _streamFromCard(
                    c1.getAttribute('data-np-title') || '',
                    c1.getAttribute('data-np-artist') || '',
                    c1.getAttribute('data-np-album') || ''
                );
            }
            return true;
        }
        t = target.closest('[data-chat-card-dl]');
        if (t) {
            var c2 = t.closest('.chat-np-card') || t.closest('.chat-wanted-card');
            if (c2) {
                _openDownloadForCard(
                    c2.getAttribute('data-np-artist') || c2.getAttribute('data-wanted-artist') || '',
                    c2.getAttribute('data-np-title') || c2.getAttribute('data-wanted-title') || '',
                    c2.getAttribute('data-np-album') || c2.getAttribute('data-wanted-album') || '',
                    c2.getAttribute('data-np-id') || c2.getAttribute('data-wanted-id') || '',
                    c2.getAttribute('data-np-src') || c2.getAttribute('data-wanted-src') || '',
                    parseInt(c2.getAttribute('data-np-dur') || c2.getAttribute('data-wanted-dur') || '0', 10),
                    c2.getAttribute('data-np-img') || c2.getAttribute('data-wanted-img') || '',
                    c2.getAttribute('data-wanted-type') || (c2.classList.contains('chat-wanted-card') ? 'album' : 'single')
                );
            }
            return true;
        }
        t = target.closest('[data-chat-card-artist]');
        if (t) {
            var c3 = t.closest('.chat-np-card') || t.closest('.chat-wanted-card');
            if (c3) {
                _openArtistPage(
                    c3.getAttribute('data-np-artist') || c3.getAttribute('data-wanted-artist') || '',
                    c3.getAttribute('data-np-id') || c3.getAttribute('data-wanted-id') || '',
                    c3.getAttribute('data-np-src') || c3.getAttribute('data-wanted-src') || ''
                );
            }
            return true;
        }
        t = target.closest('[data-chat-card-search]');
        if (t) {
            var c4 = t.closest('.chat-np-card') || t.closest('.chat-wanted-card');
            if (c4) {
                _searchFromCard(
                    c4.getAttribute('data-np-artist') || c4.getAttribute('data-wanted-artist') || '',
                    c4.getAttribute('data-np-title') || c4.getAttribute('data-wanted-title') || ''
                );
            }
            return true;
        }
        t = target.closest('[data-chat-wanted-wishlist]') || target.closest('[data-chat-card-wishlist]');
        if (t) {
            var c5 = t.closest('.chat-wanted-card') || t.closest('.chat-np-card');
            if (c5) {
                var isWanted = c5.classList.contains('chat-wanted-card');
                _addWantedToWishlist({
                    t: c5.getAttribute(isWanted ? 'data-wanted-title' : 'data-np-title') || '',
                    a: c5.getAttribute(isWanted ? 'data-wanted-artist' : 'data-np-artist') || '',
                    al: c5.getAttribute(isWanted ? 'data-wanted-album' : 'data-np-album') || '',
                    id: c5.getAttribute(isWanted ? 'data-wanted-id' : 'data-np-id') || '',
                    src: c5.getAttribute(isWanted ? 'data-wanted-src' : 'data-np-src') || '',
                    img: c5.getAttribute(isWanted ? 'data-wanted-img' : 'data-np-img') || '',
                    ty: isWanted ? (c5.getAttribute('data-wanted-type') || 'album') : 'track',
                    dur: c5.getAttribute(isWanted ? 'data-wanted-dur' : 'data-np-dur') || 0,
                    y: c5.getAttribute(isWanted ? 'data-wanted-year' : 'data-np-year') || ''
                });
            }
            return true;
        }
        return false;
    }

    async function _openDownloadForCard(artist, title, album, id, src, durationMs, imageUrl, cardType) {
        if (typeof window.openDownloadMissingModalForArtistAlbum !== 'function') {
            if (typeof showToast === 'function') showToast('Download missing modal unavailable', 'error');
            return;
        }

        var albumName = album || title;
        var isAlbum = (cardType === 'album' || cardType === 'ep');
        durationMs = Number(durationMs) || 0;
        if (durationMs > 0 && durationMs < 1000) {
            durationMs = Math.round(durationMs * 1000);
        }

        // 1. Check active audio player if duration is missing
        if (!durationMs) {
            var cur = (typeof window.getCurrentTrack === 'function' && window.getCurrentTrack())
                || window.__ssCurrentTrack
                || (typeof currentTrack !== 'undefined' ? currentTrack : null);
            if (cur && (cur.title === title || cur.name === title || !title)) {
                if (cur.duration_ms) durationMs = Math.round(Number(cur.duration_ms));
                else if (cur.duration) {
                    var rd = Number(cur.duration);
                    durationMs = rd > 1000 ? Math.round(rd) : Math.round(rd * 1000);
                }
                if (!imageUrl) imageUrl = cur.image_url || cur.album_cover_url || cur.thumb_url || '';
            }
            if (!durationMs) {
                var ap = document.getElementById('audio-player');
                if (ap && isFinite(ap.duration) && ap.duration > 0) {
                    durationMs = Math.round(ap.duration * 1000);
                }
            }
        }

        // 2. If duration, image or id is still missing, query enhanced search
        if ((!durationMs || !imageUrl || !id) && (artist || title)) {
            try {
                var searchQ = (artist ? artist + ' ' : '') + (title || '');
                var searchRes = await fetch('/api/enhanced-search', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ query: searchQ.trim() })
                });
                if (searchRes.ok) {
                    var sData = await searchRes.json();
                    var tracksList = sData.spotify_tracks || sData.tracks || [];
                    var albumsList = sData.spotify_albums || sData.albums || [];
                    if (isAlbum && albumsList.length > 0) {
                        var matchAl = albumsList.find(function (al) {
                            return al.name && title && al.name.toLowerCase() === title.toLowerCase();
                        }) || albumsList[0];
                        if (matchAl) {
                            if (!imageUrl && matchAl.image_url) imageUrl = matchAl.image_url;
                            if ((!albumName || albumName === title) && matchAl.name) albumName = matchAl.name;
                            if (!id && matchAl.id) id = String(matchAl.id);
                            if (!src && matchAl.source) src = matchAl.source;
                        }
                    } else if (tracksList.length > 0) {
                        var match = tracksList.find(function (tr) {
                            return tr.name && title && tr.name.toLowerCase() === title.toLowerCase();
                        }) || tracksList[0];
                        if (match) {
                            if (!durationMs && match.duration_ms) durationMs = match.duration_ms;
                            if (!imageUrl && match.image_url) imageUrl = match.image_url;
                            if ((!albumName || albumName === title) && match.album) albumName = match.album;
                            if (!id && match.id) id = String(match.id);
                            if (!src && match.source) src = match.source;
                        }
                    }
                }
            } catch (err) {
                console.debug('Enhanced search lookup for download modal failed:', err);
            }
        }

        var virtualId = (isAlbum ? 'album_' : 'np_') + Date.now() + '_' + Math.random().toString(36).slice(2, 7);
        var imagesArray = imageUrl ? [{ url: imageUrl }] : [];

        var spotifyTracks = [{
            id: id || virtualId,
            name: title,
            artist: artist,
            artists: [{ name: artist, id: null }],
            album: {
                name: albumName,
                id: id || null,
                album_type: isAlbum ? (cardType || 'album') : 'single',
                images: imagesArray,
                total_tracks: 1
            },
            source: src || 'spotify',
            duration_ms: durationMs || 0,
            image_url: imageUrl || null,
            total_tracks: 1
        }];

        var albumObj = {
            id: id || null,
            name: albumName,
            album_type: isAlbum ? (cardType || 'album') : 'single',
            images: imagesArray,
            artists: [{ name: artist }]
        };

        var artistObj = {
            id: null,
            name: artist,
            source: src || 'spotify'
        };

        // If it's an album and we have an ID and source, fetch the full album tracks
        if (isAlbum && id && src && src !== 'shared') {
            try {
                var albRes = await fetch('/api/spotify/album/' + encodeURIComponent(id) + '?source=' + encodeURIComponent(src) + '&name=' + encodeURIComponent(albumName) + '&artist=' + encodeURIComponent(artist));
                if (albRes.ok) {
                    var albData = await albRes.json();
                    if (albData && albData.tracks && albData.tracks.length > 0) {
                        spotifyTracks = albData.tracks.map(function (tr, idx) {
                            return {
                                id: tr.id || (virtualId + '_' + idx),
                                name: tr.name || tr.title || ('Track ' + (idx + 1)),
                                artist: artist,
                                artists: tr.artists || [{ name: artist, id: null }],
                                album: albumObj,
                                track_number: tr.track_number || (idx + 1),
                                disc_number: tr.disc_number || 1,
                                duration_ms: tr.duration_ms || 0,
                                source: src,
                                image_url: imageUrl || null
                            };
                        });
                        albumObj.total_tracks = spotifyTracks.length;
                        if (albData.images && albData.images.length) {
                            albumObj.images = albData.images;
                        }
                    }
                }
            } catch (err) {
                console.debug('[Chat] Album tracks fetch for download failed:', err);
            }
        }

        window.openDownloadMissingModalForArtistAlbum(
            virtualId,
            '[' + artist + '] ' + albumName,
            spotifyTracks,
            albumObj,
            artistObj,
            false
        );
    }

    function _openArtistPage(artist, artist_id, src) {
        if (artist_id && typeof navigateToArtistDetail === 'function') {
            navigateToArtistDetail(artist_id, artist, src);
            return;
        }
        if (typeof _navigateToArtistFromWishlist === 'function') {
            _navigateToArtistFromWishlist(artist);
            return;
        }
        _searchFromCard(artist, '');
    }

    function _searchFromCard(artist, title) {
        var qstr = ((artist ? artist + ' ' : '') + (title || '')).trim();
        if (typeof navigateToPage === 'function') {
            navigateToPage('search');
            setTimeout(function () {
                // 'search-input' is a class, not an id; the react search bar is the only input
                var inp = document.getElementById('enhanced-search-input');
                if (inp) {
                    inp.value = qstr;
                    inp.dispatchEvent(new Event('input', { bubbles: true }));
                    inp.focus();
                }
            }, 300);
        }
    }

    function _streamFromCard(title, artist, album) {
        if (typeof showToast === 'function') showToast('🔍 Finding preview for "' + title + '"…', 'info');
        fetch('/api/enhanced-search/stream-track', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                track_name: title,
                artist_name: artist,
                album_name: album || ''
            })
        })
        .then(function (r) { return r.json(); })
        .then(function (res) {
            if (res && res.success && res.track) {
                if (typeof startStream === 'function') {
                    startStream(res.track);
                } else if (typeof setTrackInfo === 'function') {
                    setTrackInfo(res.track);
                }
                if (typeof showToast === 'function') showToast('▶ Playing preview for ' + title, 'success');
            } else {
                if (typeof showToast === 'function') showToast((res && res.error) || 'Could not find a stream preview for this track', 'warning');
            }
        })
        .catch(function () {
            if (typeof showToast === 'function') showToast('Failed to start stream preview', 'error');
        });
    }

    async function _addWantedToWishlist(w) {
        if (!w || (!w.t && !w.a)) return;
        var title = w.t || 'Unknown Title';
        var artist = w.a || 'Unknown Artist';
        var albumName = w.al || w.t || title;
        var imgUrl = w.img || '';
        var src = w.src || 'spotify';
        if (src === 'shared') src = 'spotify';
        var id = w.id || '';
        var ty = (w.ty || 'album').toLowerCase();
        var isAlbum = (ty === 'album' || ty === 'ep');

        if (typeof showToast === 'function') {
            showToast('Loading ' + (isAlbum ? 'album details' : 'track') + ' for wishlist…', 'info');
        }

        var fullAlbumData = null;
        var tracks = [];

        // 1. If it's an album and we have an ID and source, fetch the full album tracks directly
        if (isAlbum && id && src) {
            try {
                var albRes = await fetch('/api/spotify/album/' + encodeURIComponent(id) + '?source=' + encodeURIComponent(src) + '&name=' + encodeURIComponent(albumName) + '&artist=' + encodeURIComponent(artist));
                if (albRes.ok) {
                    fullAlbumData = await albRes.json();
                }
            } catch (e) {
                console.debug('[Chat] Direct album fetch failed:', e);
            }
        }

        // 2. If we don't have full album data, or if id was missing, query enhanced-search
        if ((isAlbum && (!fullAlbumData || !fullAlbumData.tracks || !fullAlbumData.tracks.length)) || !id || !imgUrl) {
            try {
                var searchQ = (artist !== 'Unknown Artist' ? artist + ' ' : '') + title;
                var sr = await fetch('/api/enhanced-search', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ query: searchQ.trim() })
                }).then(function (r) { return r.ok ? r.json() : null; });
                if (sr) {
                    var als = sr.albums || sr.spotify_albums || [];
                    var trs = sr.tracks || sr.spotify_tracks || [];
                    if (isAlbum && als.length > 0) {
                        var matchAl = als.find(function (a) {
                            return a.name && title && a.name.toLowerCase() === title.toLowerCase();
                        }) || als[0];
                        if (matchAl) {
                            if (!id) id = String(matchAl.id || '');
                            if (!imgUrl && matchAl.image_url) imgUrl = matchAl.image_url;
                            if (matchAl.source) src = matchAl.source;
                            if (matchAl.name) albumName = matchAl.name;
                            // Fetch full tracks using the resolved ID and source
                            if (id) {
                                var albRes2 = await fetch('/api/spotify/album/' + encodeURIComponent(id) + '?source=' + encodeURIComponent(src) + '&name=' + encodeURIComponent(albumName) + '&artist=' + encodeURIComponent(artist));
                                if (albRes2.ok) {
                                    fullAlbumData = await albRes2.json();
                                }
                            }
                        }
                    } else if (!isAlbum && trs.length > 0) {
                        var matchTr = trs.find(function (t) {
                            return t.name && title && t.name.toLowerCase() === title.toLowerCase();
                        }) || trs[0];
                        if (matchTr) {
                            if (!id) id = String(matchTr.id || '');
                            if (!imgUrl && matchTr.image_url) imgUrl = matchTr.image_url;
                            if (matchTr.album) albumName = matchTr.album;
                            if (matchTr.source) src = matchTr.source;
                            if (matchTr.duration_ms) w.dur = matchTr.duration_ms;
                        }
                    }
                }
            } catch (e) {
                console.debug('[Chat] Enhanced-search fallback for wishlist failed:', e);
            }
        }

        // 3. Build albumObj and tracks array with full context
        var artistImg = (fullAlbumData && fullAlbumData.artists && fullAlbumData.artists[0] && fullAlbumData.artists[0].image_url) || w.ar_img || _npArtCache['artist|||' + artist.toLowerCase().trim()] || '';
        var artistId = (fullAlbumData && fullAlbumData.artists && fullAlbumData.artists[0] && fullAlbumData.artists[0].id) || w.ar_id || null;
        var albumId = (fullAlbumData && fullAlbumData.id) || w.al_id || id || null;

        var albumObj = {
            id: albumId,
            name: (fullAlbumData && fullAlbumData.name) || albumName,
            album_type: ty,
            image_url: (fullAlbumData && fullAlbumData.images && fullAlbumData.images[0] && fullAlbumData.images[0].url) || imgUrl,
            images: (fullAlbumData && fullAlbumData.images && fullAlbumData.images.length)
                ? fullAlbumData.images
                : (imgUrl ? [{ url: imgUrl }] : []),
            artists: (fullAlbumData && fullAlbumData.artists && fullAlbumData.artists.length)
                ? fullAlbumData.artists
                : [{ name: artist, id: artistId, image_url: artistImg }],
            release_date: (fullAlbumData && fullAlbumData.release_date) || w.y || '',
            total_tracks: (fullAlbumData && fullAlbumData.total_tracks) || w.tot || 0,
            source: src
        };

        var artistObj = {
            id: artistId,
            name: artist,
            image_url: artistImg,
            source: src
        };

        if (fullAlbumData && fullAlbumData.tracks && fullAlbumData.tracks.length > 0) {
            tracks = fullAlbumData.tracks.map(function (tr, idx) {
                return {
                    id: tr.id || ('wanted_' + id + '_' + idx),
                    name: tr.name || tr.title || ('Track ' + (idx + 1)),
                    artist: artist,
                    artists: (tr.artists && tr.artists.length) ? tr.artists : [{ name: artist }],
                    album: albumObj,
                    track_number: tr.track_number || (idx + 1),
                    disc_number: tr.disc_number || 1,
                    duration_ms: tr.duration_ms || 0,
                    image_url: albumObj.image_url,
                    source: src
                };
            });
            albumObj.total_tracks = tracks.length;
        } else {
            tracks = [{
                id: id || ('wanted_' + Date.now()),
                name: title,
                artist: artist,
                artists: [{ name: artist }],
                album: albumObj,
                track_number: 1,
                total_tracks: 1,
                duration_ms: Number(w.dur) || 0,
                image_url: imgUrl,
                source: src
            }];
        }

        // Use openAddToWishlistModal if available (the proper standard)
        if (typeof window.openAddToWishlistModal === 'function') {
            try {
                window.openAddToWishlistModal(albumObj, artistObj, tracks, ty, null);
                return;
            } catch (err) {
                console.error('[Chat] openAddToWishlistModal failed:', err);
                if (typeof showToast === 'function') showToast('Could not open wishlist modal', 'error');
            }
            return;
        }

        // Fallback: direct API call
        try {
            var trackObj = tracks[0] || {
                id: id || 'wanted_' + Date.now(),
                name: title,
                artist: artist,
                artists: [{ name: artist }],
                duration_ms: 0,
                source: src
            };
            var res = await fetch('/api/add-album-to-wishlist', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    track: trackObj,
                    artist: { id: null, name: artist, source: src },
                    album: { id: id || null, name: albumName, album_type: ty, images: imgUrl ? [{ url: imgUrl }] : [] },
                    source_type: ty,
                    source_context: { album_name: albumName, artist_name: artist, album_type: ty }
                })
            });
            var result = await res.json();
            if (result.success) {
                if (typeof showToast === 'function') showToast('✅ Added "' + title + '" to Wishlist!', 'success');
            } else {
                if (typeof showToast === 'function') showToast(result.error || 'Failed to add to wishlist', 'error');
            }
        } catch (err) {
            console.error('[Chat] Failed to add to wishlist:', err);
            if (typeof showToast === 'function') showToast('Failed to add to wishlist', 'error');
        }
    }

    function _fmtBytes(n) {
        n = Number(n) || 0;
        if (n >= 1024 * 1024 * 1024) return (n / (1024 * 1024 * 1024)).toFixed(1) + ' GB';
        if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + ' MB';
        if (n >= 1024) return (n / 1024).toFixed(0) + ' KB';
        return n + ' B';
    }

    // ── now-playing sharing (opt-in) ───────────────────────────────────────
    // The media player calls this whenever the local track changes; we relay it
    // to the room as np.set so the member list can show what everyone's on.
    // OFF by default and gated behind chat_np — this is a PUBLIC Soulseek room,
    // and what you listen to is nobody's business unless you say so.
    var _npLast = '';
    var _npLastAt = 0;

    function _npEnabled() {
        try { return localStorage.getItem('chat_np') === '1'; } catch (e) { return false; }
    }

    window.__ssNowPlaying = function (track) {
        // the room the chat page last showed (setRoom): presence follows you
        // around the app once you've been in a room, as it did before, and
        // stops while you're in a DM
        if (!_npEnabled() || !state.canSend || !state.room || !state.viewing) return;
        var t = String((track && (track.title || track.name)) || '').slice(0, 120);
        var a = String((track && track.artist) || '').slice(0, 80);
        var sig = t + ' | ' + a;
        if (sig === _npLast) return;                       // same track, no chatter
        if (t && Date.now() - _npLastAt < 5000) return;    // rapid skipping: don't spam
        _npLast = sig;
        _npLastAt = Date.now();
        sendProtocol('np.set', t ? { t: t, a: a } : {});    // empty payload = stopped
    };

    // ── mention/reply ping (opt-in) ────────────────────────────────────────
    // Fires only for someone ELSE @-mentioning us or replying to one of our
    // messages. Never our own text, throttled so a burst can't machine-gun,
    // and silent until the user turns it on (chat_ping localStorage).
    var _lastPingAt = 0;

    function _chatPing() {
        var on = false;
        try { on = localStorage.getItem('chat_ping') === '1'; } catch (e) { /* private mode */ }
        if (!on) return;
        var now = Date.now();
        if (now - _lastPingAt < 4000) return;         // one ping per burst
        _lastPingAt = now;
        // Synthesized two-tone blip — no asset to ship, no autoplay policy fight
        // (the user has already interacted with the page by the time this fires).
        try {
            var Ctx = window.AudioContext || window.webkitAudioContext;
            if (!Ctx) return;
            var ctx = _chatPing._ctx || (_chatPing._ctx = new Ctx());
            if (ctx.state === 'suspended' && ctx.resume) ctx.resume();
            [[880, 0], [1245, 0.09]].forEach(function (pair) {
                var osc = ctx.createOscillator(), gain = ctx.createGain();
                osc.type = 'sine';
                osc.frequency.value = pair[0];
                var t0 = ctx.currentTime + pair[1];
                gain.gain.setValueAtTime(0.0001, t0);
                gain.gain.exponentialRampToValueAtTime(0.12, t0 + 0.012);
                gain.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.16);
                osc.connect(gain); gain.connect(ctx.destination);
                osc.start(t0); osc.stop(t0 + 0.18);
            });
        } catch (e) { /* audio unavailable — stay silent */ }
    }

    // the embed chips renderRich draws (▶ play, 🎵 jukebox, spotify, deezer,
    // soundcloud, image) and their cards' ✕. one place for both pages: this
    // page's click handler and the React chat page (ChatPage.embedAction)
    // call it; true when the click was one of these. the cards swap in
    // where the chip was, inside the message's own html.
    function _embedAction(target, onJukebox) {
        if (!target || !target.closest) return false;
        var t = target.closest('[data-chat-embed-yt]');
        if (t) {
            var vid = t.getAttribute('data-chat-embed-yt');
            var jbxBtn = t.nextElementSibling && t.nextElementSibling.matches('[data-chat-jbx-add]') ? t.nextElementSibling : null;
            if (jbxBtn) jbxBtn.remove();
            t.outerHTML = '<div class="chat-embed-card chat-embed-card--yt" data-embed-yt="' + attr(vid) + '">' +
                '<div class="chat-embed-card-head">' +
                    '<div class="chat-embed-card-brand">' +
                        '<span class="chat-embed-dot chat-embed-dot--yt"></span>' +
                        '<span class="chat-embed-brand-label">YouTube Video</span>' +
                    '</div>' +
                    '<div class="chat-embed-card-actions">' +
                        '<button type="button" class="chat-embed-card-btn chat-embed-card-btn--jbx" data-chat-jbx-add="' + attr(vid) + '" title="Queue to Room Jukebox">🎵 Jukebox</button>' +
                        '<a href="https://www.youtube.com/watch?v=' + encodeURIComponent(vid) + '" target="_blank" rel="noopener noreferrer" class="chat-embed-card-btn" title="Open on YouTube">↗ Watch</a>' +
                        '<button type="button" class="chat-embed-card-btn chat-embed-card-btn--close" data-chat-embed-close title="Close Player">✕</button>' +
                    '</div>' +
                '</div>' +
                '<div class="chat-embed-card-body">' +
                    '<span class="chat-embed-frame"><iframe src="https://www.youtube-nocookie.com/embed/' +
                    attr(vid) +
                    '?autoplay=1&rel=0&playsinline=1" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share" allowfullscreen ' +
                    'referrerpolicy="strict-origin-when-cross-origin" loading="lazy"></iframe></span>' +
                '</div>' +
            '</div>';
            return true;
        }
        t = target.closest('[data-chat-jbx-add]');
        if (t) {
            var jvid = t.getAttribute('data-chat-jbx-add');
            if (jvid && onJukebox) onJukebox(jvid);
            return true;
        }
        t = target.closest('[data-chat-embed-spotify]');
        if (t) {
            var spPath = t.getAttribute('data-chat-embed-spotify');
            var isAlbum = spPath.indexOf('album') === 0 || spPath.indexOf('playlist') === 0;
            var sph = isAlbum ? 352 : 152;
            t.outerHTML = '<div class="chat-embed-card chat-embed-card--spotify">' +
                '<div class="chat-embed-card-head">' +
                    '<div class="chat-embed-card-brand">' +
                        '<span class="chat-embed-dot chat-embed-dot--sp"></span>' +
                        '<span class="chat-embed-brand-label">Spotify Player</span>' +
                    '</div>' +
                    '<div class="chat-embed-card-actions">' +
                        '<a href="https://open.spotify.com/' + attr(spPath) + '" target="_blank" rel="noopener noreferrer" class="chat-embed-card-btn" title="Open on Spotify">↗ Open</a>' +
                        '<button type="button" class="chat-embed-card-btn chat-embed-card-btn--close" data-chat-embed-close title="Close Player">✕</button>' +
                    '</div>' +
                '</div>' +
                '<div class="chat-embed-card-body">' +
                    '<iframe class="chat-embed-spotify-frame" src="https://open.spotify.com/embed/' + attr(spPath) + '?utm_source=generator&theme=0" ' +
                    'width="100%" height="' + sph + '" frameborder="0" allowfullscreen="" ' +
                    'allow="autoplay; clipboard-write; encrypted-media; fullscreen; picture-in-picture" ' +
                    'loading="lazy" referrerpolicy="no-referrer"></iframe>' +
                '</div>' +
            '</div>';
            return true;
        }
        t = target.closest('[data-chat-embed-deezer]');
        if (t) {
            var dzPath = t.getAttribute('data-chat-embed-deezer');
            var isDzAlb = dzPath.indexOf('album') === 0 || dzPath.indexOf('playlist') === 0;
            var dzh = isDzAlb ? 300 : 150;
            t.outerHTML = '<div class="chat-embed-card chat-embed-card--deezer">' +
                '<div class="chat-embed-card-head">' +
                    '<div class="chat-embed-card-brand">' +
                        '<span class="chat-embed-dot chat-embed-dot--dz"></span>' +
                        '<span class="chat-embed-brand-label">Deezer Player</span>' +
                    '</div>' +
                    '<div class="chat-embed-card-actions">' +
                        '<a href="https://www.deezer.com/' + attr(dzPath) + '" target="_blank" rel="noopener noreferrer" class="chat-embed-card-btn" title="Open on Deezer">↗ Open</a>' +
                        '<button type="button" class="chat-embed-card-btn chat-embed-card-btn--close" data-chat-embed-close title="Close Player">✕</button>' +
                    '</div>' +
                '</div>' +
                '<div class="chat-embed-card-body">' +
                    '<iframe class="chat-embed-deezer-frame" src="https://widget.deezer.com/widget/dark/' + attr(dzPath) + '" ' +
                    'width="100%" height="' + dzh + '" frameborder="0" allowtransparency="true" ' +
                    'allow="encrypted-media; clipboard-write" loading="lazy" referrerpolicy="no-referrer"></iframe>' +
                '</div>' +
            '</div>';
            return true;
        }
        t = target.closest('[data-chat-embed-sc]');
        if (t) {
            var scRaw = decodeURIComponent(t.getAttribute('data-chat-embed-sc'));
            t.outerHTML = '<div class="chat-embed-card chat-embed-card--sc">' +
                '<div class="chat-embed-card-head">' +
                    '<div class="chat-embed-card-brand">' +
                        '<span class="chat-embed-dot chat-embed-dot--sc"></span>' +
                        '<span class="chat-embed-brand-label">SoundCloud Player</span>' +
                    '</div>' +
                    '<div class="chat-embed-card-actions">' +
                        '<a href="' + attr(scRaw) + '" target="_blank" rel="noopener noreferrer" class="chat-embed-card-btn" title="Open on SoundCloud">↗ Open</a>' +
                        '<button type="button" class="chat-embed-card-btn chat-embed-card-btn--close" data-chat-embed-close title="Close Player">✕</button>' +
                    '</div>' +
                '</div>' +
                '<div class="chat-embed-card-body">' +
                    '<iframe class="chat-embed-sc-frame" width="100%" height="166" scrolling="no" frameborder="no" allow="autoplay" ' +
                    'src="https://w.soundcloud.com/player/?url=' + encodeURIComponent(scRaw) + '&color=%23ff5500&auto_play=true&hide_related=true&show_comments=false&show_user=true&show_reposts=false&show_teaser=false" ' +
                    'loading="lazy" referrerpolicy="no-referrer"></iframe>' +
                '</div>' +
            '</div>';
            return true;
        }
        t = target.closest('[data-chat-embed-close]');
        if (t) {
            var card = t.closest('.chat-embed-card');
            if (card) {
                var ytid = card.getAttribute('data-embed-yt');
                if (ytid) {
                    card.outerHTML = '<button type="button" class="chat-embed-chip chat-embed-chip--yt" data-chat-embed-yt="' +
                        attr(ytid) + '" title="Play YouTube video inline in chat">▶ play</button>' +
                        ' <button type="button" class="chat-embed-action chat-embed-action--jbx" data-chat-jbx-add="' +
                        attr(ytid) + '" title="Queue to Room Jukebox">🎵 jukebox</button>';
                } else {
                    card.remove();
                }
            }
            return true;
        }
        t = target.closest('[data-chat-embed-img]');
        if (t) {
            t.outerHTML = '<img class="chat-embed-img" loading="lazy" referrerpolicy="no-referrer" src="' +
                t.getAttribute('data-chat-embed-img').replace(/"/g, '&quot;') + '" ' +
                'onerror="this.replaceWith(document.createTextNode(\'(image failed to load)\'))">';
            return true;
        }
        return false;
    }

    // ── no page any more ─────────────────────────────────────────────────────
    // The chat page is React (webui/src/routes/chat) since the handover: its
    // root carries #chat-page and chat.js's markup left index.html. chat.js
    // keeps only its app-wide parts (nav badges, PM + mention toasts,
    // message-this-user, and the renderers and builders the React page
    // calls through window.ChatPage). It binds nothing, polls nothing and
    // never touches the React root.

    // the React chat page is on screen (either side)
    function chatShowing() {
        var page = document.getElementById('chat-page');
        return !!(page && page.offsetParent !== null && !document.hidden);
    }

    // ...and showing that room, not a DM or another room: mention toasts and
    // the room's share of the nav badge stay quiet only then
    function roomOnScreen(room) {
        return chatShowing() && state.pageUp && state.viewing && !!room && room === state.room;
    }

    // ── socket push (P3): nav badges + PM toasts, no page required ───────────
    var unread = { room: 0, pms: 0 };

    function updateBadges() {
        var total = unread.room + unread.pms;
        ['chat-nav-badge', 'video-chat-nav-badge'].forEach(function (id) {
            var b = document.getElementById(id);
            if (!b) return;
            if (total > 0) { b.textContent = total > 99 ? '99+' : String(total); b.classList.remove('hidden'); }
            else { b.classList.add('hidden'); }
        });
    }

    var _selfFetched = false;

    function _ensureSelf() {
        // mention pings must work even if the chat page was never opened this
        // session — one lazy status fetch on the first pushed room message
        if (_selfFetched || state.selfName) return;
        _selfFetched = true;
        getJSON('/api/chat/status').then(function (res) {
            if (res.ok) {
                state.selfName = String(res.body.username || '');
                // the page never opened this session: the home room's bus still
                // reaches us (share offers, challenges, an opponent's sync)
                if (!state.room && res.body.room) {
                    state.room = String(res.body.room);
                    state.canSend = !!res.body.can_send;
                }
            }
            return res.ok;
        }, function () { return false; }).then(function (ok) {
            // the pushes that came while we asked who we are. no answer: they
            // go (a replay would only ask again at once), and the next push
            // asks afresh
            var waiting = _busWaiting;
            _busWaiting = [];
            if (!ok || !state.selfName) { _selfFetched = false; return; }
            waiting.forEach(onRoomProtocol);
        });
    }

    function sendProtocol(kind, fields) {
        // One-liner for features: fire a coordination event into the room.
        // Respects the send gate server-side; failures are silent (fun-grade).
        var p = Object.assign({ k: kind }, fields || {});
        return postJSON('/api/chat/room/protocol', { room: state.room, p: p });
    }

    // Chat & Arcade isn't part of every profile (chat.use). the server only
    // pushes to the ones that have it (#2191); this is the same answer here,
    // for a socket that joined before an admin turned it off, so a push never
    // makes the page ask /api/chat and toast the refusal
    function _chatAllowed() {
        var p = window.SoulSyncPerms;
        if (!p || typeof p.live !== 'function' || !p.live()) return true;
        return !!p.on('chat.use');
    }

    function onRoomMessages(d) {
        if (!_chatAllowed()) return;
        _ensureSelf();
        // a mention pings you wherever you are in the app (Discord behavior)
        var mentioned = (d && d.messages || []).filter(function (m) {
            return mentionsMe(m.message);
        });
        var room = (d && d.room) || state.room || '';
        // reading that very room right now: the page shows it, nothing to say.
        // a DM, another room or another page all still hear about it
        var reading = roomOnScreen(room);
        if (mentioned.length && !reading && typeof showToast === 'function') {
            showToast('💬 ' + (mentioned[0].username || 'someone') +
                ' mentioned you in # ' + (room || 'chat'), 'info', null,
                room ? { action: { label: 'Open', run: function () { openChat({ room: room }); } } } : null);
        }
        // the React page merges the push itself (core.js re-sends it as
        // ss:chat-room-message); while that room is on screen it's being read
        if (reading) {
            if (unread.room) markRoomSeen();
            return;
        }
        unread.room += (d && d.messages ? d.messages.length : 0);
        updateBadges();
    }

    // the React page clears the room's share of the badge when it opens (the
    // PM share clears through slskd acknowledge when a conversation is read)
    function markRoomSeen() {
        unread.room = 0; updateBadges();
    }

    function onUnread(d) {
        if (!_chatAllowed()) return;
        unread.pms = (d && d.pms) || 0;
        // Only a RISING count toasts (server sets grew; reads clearing the flag
        // stay quiet) — showToast journals it into the bell + history for free.
        if (d && d.grew && typeof showToast === 'function') {
            var users = (d.users || []).filter(Boolean);
            var who = users.join(', ');
            showToast('New Soulseek message' + (who ? ' from ' + who : '') +
                      ' — open Chat to reply', 'info', null,
                      users.length ? { action: { label: 'Reply', run: function () { openChat({ pm: users[0] }); } } } : null);
        }
        updateBadges();
    }

    // ── message-this-user from anywhere (P4) ─────────────────────────────────
    // Any surface can render `<button data-chat-msg-user="name">` (download
    // rows, search results…) — this one delegated handler navigates to the
    // Chat page via the REAL nav link (both sides' routers do the rest) and
    // opens the conversation. No inline onclick = no inline-JS escaping traps.
    // The React page opens it: it takes window.__ssChatOpenPm when it boots,
    // and ss:chat-open-pm when it is already open.
    function messageUser(username) {
        if (!username) return;
        openChat({ pm: String(username) });
    }

    // open the chat page on a room or a DM, from anywhere (message-this-user,
    // a toast's Open). the music side links straight to /chat?room= or
    // ?pm= (the url alone opens it, mounted or not); the video side goes
    // through its nav (it keeps the shell on the video side) and hands the
    // target over: window.__ssChatOpen, which boot takes, and ss:chat-open
    // for a page that's already up
    function openChat(target) {
        if (!target || !(target.pm || target.room)) return;
        var t = target.pm ? { pm: String(target.pm) } : { room: String(target.room) };
        var onVideo = document.body.getAttribute('data-side') === 'video';
        var router = window.SoulSyncWebRouter;
        if (!onVideo && router && typeof router.navigateToHref === 'function') {
            router.navigateToHref('/chat?' + (t.pm ? 'pm=' + encodeURIComponent(t.pm)
                                                     : 'room=' + encodeURIComponent(t.room)));
            return;
        }
        window.__ssChatOpen = t;
        var link = document.querySelector(onVideo
            ? '.nav-button[data-video-page="video-chat"]'
            : '.nav-button[data-page="chat"]');
        if (link) link.click();
        try { window.dispatchEvent(new CustomEvent('ss:chat-open', { detail: t })); }
        catch (e) { /* old browser: the page takes it when it boots */ }
    }

    // CAPTURE phase: the username sits inside cards with their own click
    // handlers (album expand etc.) — messaging must win, not toggle the card.
    document.addEventListener('click', function (e) {
        var t = e.target.closest('[data-chat-msg-user]');
        if (!t) return;
        e.preventDefault(); e.stopPropagation();
        messageUser(t.getAttribute('data-chat-msg-user'));
    }, true);

    // ── the room's bus off the page ─────────────────────────────────────────
    // core.js hands every room bus push here (chat:room_protocol). while the
    // React page shows the room it handles the bus itself and this stands
    // down; on a DM or off the page, what can't wait for you still happens,
    // as it did when chat.js's page sat hidden behind every other page:
    //   - a direct share offer addressed to us pings, says so, and waits for
    //     the page (takePendingShare), or is accepted at once when the
    //     auto-accept setting says so
    //   - "@x accepted your share", and "x challenged you" in the Arcade
    //   - an opponent's sync gets its answer and a battleship shot at our
    //     fleet gets ours, so their game doesn't stall while we're elsewhere
    var _busSeen = {};
    var _busSeenOrder = [];
    var _arcAnswered = {};
    var _arcChallenged = {};
    var _bsAnswered = {};
    var PENDING_SHARE_KEY = 'chat_pending_share';
    var ARC_ANSWER_SPREAD = 6000;
    var ARC_VARIANT_NAME = { chess: 'chess', connect4: 'Connect 4', battleship: 'Battleship',
                             othello: 'Othello', gomoku: 'Gomoku' };

    function _addressedToUs(p) {
        return typeof p.to === 'string' && !!state.selfName &&
            p.to.toLowerCase() === state.selfName.toLowerCase();
    }

    // the page handles its room's bus only while that room is the view: on a
    // DM (or away from the page) nothing of it reaches the page, so this does
    function _pageHasBus() {
        return !!(state.pageUp && state.viewing);
    }

    var _busWaiting = [];

    function onRoomProtocol(d) {
        if (!_chatAllowed() || _pageHasBus() || !d) return;
        _ensureSelf();
        if (!state.selfName || !state.room) {
            // who we are (and our room) is still on its way: hold the push
            if (_busWaiting.length < 50) _busWaiting.push(d);
            return;
        }
        if (d.room !== state.room) return;
        var fresh = [];
        (d.events || []).forEach(function (e) {
            if (!e || !e.p || typeof e.p.k !== 'string') return;
            var key = (e.username || '') + '|' + (e.timestamp || '') + '|' + JSON.stringify(e.p);
            if (_busSeen[key]) return;                  // a push can come twice
            _busSeen[key] = 1;
            _busSeenOrder.push(key);
            if (_busSeenOrder.length > 500) delete _busSeen[_busSeenOrder.shift()];
            fresh.push(e);
        });
        var room = d.room;
        var games = false;
        fresh.forEach(function (e) {
            var p = e.p;
            var from = String(e.username || '');
            if (p.k.slice(0, 3) === 'gm.') games = true;
            if (!from || from === state.selfName) return;
            if (p.k === 'want.share' && _addressedToUs(p)) {
                _offPageShareOffer(room, from, p);
            } else if (p.k === 'want.accept' && _addressedToUs(p)) {
                _ovToast('🎉 @' + from + ' accepted your share of "' + (p.t || 'wanted release') + '"!', 'success');
            } else if (p.k === 'gm.new' && p.o === state.selfName) {
                var gid = String(p.g || '');
                if (!gid || _arcChallenged[gid]) return;
                _arcChallenged[gid] = 1;
                if (typeof showToast === 'function') {
                    showToast('⚔ ' + from + ' challenged you to ' +
                        (ARC_VARIANT_NAME[String(p.v || 'chess')] || 'chess') +
                        ": it's waiting in the Arcade", 'info', null,
                        { action: { label: 'Open', run: function () { openChat({ room: room }); } } });
                }
            }
        });
        if (games) _offPageGames(room, fresh);
    }

    // ── a share offered to us ───────────────────────────────────────────────
    function _offPageShareOffer(room, from, p) {
        _chatPing();
        var auto = false;
        try { auto = localStorage.getItem('chat_autoshare') === '1'; } catch (e) { /* private mode */ }
        if (auto) {
            _ovToast('⚡ Auto-accepting share for "' + (p.t || 'release') + '" from @' + from + '…', 'info');
            _acceptShareOffPage(room, from, p);
            return;
        }
        // the page shows it when it opens (takePendingShare)
        try {
            sessionStorage.setItem(PENDING_SHARE_KEY,
                JSON.stringify({ room: room, from: from, p: p, at: Date.now() }));
        } catch (e) { /* private mode: the toast still says so */ }
        if (typeof showToast === 'function') {
            showToast('⚡ @' + from + ' offered you "' + (p.t || 'a release') + '": open Chat to accept',
                'info', null,
                { action: { label: 'Open', run: function () { openChat({ room: room }); } } });
        }
    }

    function _offerFiles(p) {
        var files = (Array.isArray(p.tr) ? p.tr : []).map(function (s) {
            var parts = String(s).split('|');
            return { filename: parts[0], size: Number(parts[1]) || 0 };
        }).filter(function (f) { return f.filename; });
        return { files: files, complete: files.length > 0 && files.length >= (Number(p.cnt) || 0) };
    }

    function _acceptShareOffPage(room, from, p) {
        var o = _offerFiles(p);
        var listed = (!o.complete && p.dir)
            ? getJSON('/api/chat/user/' + encodeURIComponent(from) + '/shares/files?dir=' +
                      encodeURIComponent(p.dir)).then(function (res) {
                  var all = ((res.ok && res.body && res.body.files) || []).map(function (f) {
                      return { filename: f.filename, size: Number(f.size) || 0 };
                  });
                  return all.length ? all : o.files;
              }).catch(function () { return o.files; })
            : Promise.resolve(o.files);
        return listed.then(function (files) {
            if (!files.length) { _ovToast('That share offer named no files', 'error'); return false; }
            return postJSON('/api/chat/user/' + encodeURIComponent(from) + '/download',
                            { files: files }).then(function (res) {
                if (!res.ok) {
                    _ovToast((res.body && res.body.error) || 'Could not queue shared download', 'error');
                    return false;
                }
                var n = (res.body && res.body.queued) || files.length;
                _ovToast('📥 Queued ' + n + ' track' + (n === 1 ? '' : 's') + ' from @' + from +
                         ', check Downloads!', 'success');
                postJSON('/api/chat/room/protocol', { room: room, p: {
                    k: 'want.accept', to: from,
                    t: String(p.t || '').slice(0, 120), a: String(p.a || '').slice(0, 120) } });
                return true;
            });
        });
    }

    // an offer nobody looked at for half an hour has gone stale (the sharer
    // moved on): the page doesn't pop it up out of nowhere
    var PENDING_SHARE_TTL = 30 * 60 * 1000;

    function takePendingShare() {
        var raw = null;
        try {
            raw = sessionStorage.getItem(PENDING_SHARE_KEY);
            sessionStorage.removeItem(PENDING_SHARE_KEY);
        } catch (e) { return null; }
        if (!raw) return null;
        try {
            var o = JSON.parse(raw);
            if (!o || !o.from || !o.p) return null;
            if (typeof o.at !== 'number' || Date.now() - o.at > PENDING_SHARE_TTL) return null;
            return o;
        } catch (e) { return null; }
    }

    // ── an opponent's game, while we're elsewhere ───────────────────────────
    // the fold needs the room's whole bus (archived game carriers included),
    // so a game event reads the room once and folds it, as the page does
    function _roomGames(room) {
        var CG = window.ChatGames;
        if (!CG || !CG.reduceGames) return Promise.resolve(null);
        return getJSON('/api/chat/room?room=' + encodeURIComponent(room)).then(function (res) {
            if (!res.ok || !res.body) return null;
            var log = res.body.protocol || [];
            var st = CG.reduceGames(log.slice(), Date.now());
            var CP = window.ChatProtocol;
            var kills = (CP && CP.reduceGameKills) ? CP.reduceGameKills(log.slice()) : {};
            Object.keys(kills || {}).forEach(function (id) { delete st.games[id]; });
            return st;
        }).catch(function () { return null; });
    }

    function _seatOf(g) {
        if (!g || !state.selfName) return '';
        return g.white === state.selfName ? 'w' : g.black === state.selfName ? 'b' : '';
    }

    function _answerDelay() {
        var h = 0, s = state.selfName || '';
        for (var i = 0; i < s.length; i++) h = ((h << 5) - h + s.charCodeAt(i)) | 0;
        return Math.abs(h) % ARC_ANSWER_SPREAD;
    }

    function _syncNeedsAnswer(g, p) {
        var CG = window.ChatGames;
        if (!g || g.status !== 'live' || typeof p.n !== 'number') return false;
        if (!(g.ply > p.n) && !p.r) return false;          // they aren't behind
        var slot = g.answers && g.answers[g.fen];
        return (slot ? Object.keys(slot.by).length : 0) < ((CG && CG.STATE_QUORUM) || 2);
    }

    function _gameMove(room, g, uci) {
        var CG = window.ChatGames;
        var next = CG && CG.previewMove ? CG.previewMove(g, uci, _seatOf(g)) : null;
        if (!next) return null;                             // never an illegal move on the bus
        return postJSON('/api/chat/room/protocol', { room: room, p: {
            k: 'gm.move', g: g.id, v: g.variant, n: g.ply, m: uci, f: next.fen } });
    }

    // our truthful answer to the shot just fired at our fleet (-chat.battleship.ts answerFor)
    function _bsAnswer(bs, seat, board) {
        if (!bs || bs.pending !== seat) return null;
        var shots = (bs.shots && bs.shots[seat === 'w' ? 'b' : 'w']) || [];
        if (!shots.length) return null;
        var idx = shots[shots.length - 1];
        var res = 'miss';
        var ship = board[idx];
        if (ship && ship !== '.') {
            var hit = 0, len = 0;
            for (var i = 0; i < board.length; i++) {
                if (board[i] !== ship) continue;
                len++;
                if (shots.indexOf(i) !== -1) hit++;
            }
            res = hit >= len ? 'sunk' : 'hit';
        }
        return { key: shots.length, res: res };
    }

    function _offPageGames(room, fresh) {
        if (!state.canSend || !window.ChatGames) return;
        _roomGames(room).then(function (st) {
            if (!st || _pageHasBus() || room !== state.room) return;
            // answer somebody's sync, each client at its own moment
            fresh.forEach(function (e) {
                var p = e.p;
                if (p.k !== 'gm.sync' || e.username === state.selfName) return;
                var g0 = st.games[String(p.g)];
                if (!_syncNeedsAnswer(g0, p)) return;
                var key = g0.id + '|' + e.username + '|' + p.n;
                if (_arcAnswered[key]) return;
                _arcAnswered[key] = 1;
                setTimeout(function () {
                    // re-read: others may have answered, or the game moved on
                    _roomGames(room).then(function (later) {
                        var g = later && later.games[String(p.g)];
                        if (!g || _pageHasBus() || !_syncNeedsAnswer(g, p)) return;
                        postJSON('/api/chat/room/protocol', { room: room, p: {
                            k: 'gm.state', g: g.id, n: g.ply, f: g.fen } });
                    });
                }, _answerDelay());
            });
            // battleship: answer a shot at our fleet from the board only we hold,
            // and reveal it once it's down
            st.order.forEach(function (id) {
                var g = st.games[id];
                if (!g || g.variant !== 'battleship' || g.status !== 'live') return;
                var seat = _seatOf(g);
                if (!seat) return;
                var bs = null, secret = null;
                try { bs = JSON.parse(g.fen); } catch (err) { return; }
                try { secret = JSON.parse(localStorage.getItem('chat_bs_' + g.id) || 'null'); }
                catch (err) { secret = null; }
                if (!secret || !secret.board) return;
                var ans = _bsAnswer(bs, seat, secret.board);
                var akey = ans ? g.id + '|' + ans.key : '';
                if (ans && !_bsAnswered[akey]) {
                    // held while it's on its way; a refused send is tried again
                    var sent = _gameMove(room, g, 'r:' + ans.res);
                    if (sent) {
                        _bsAnswered[akey] = 1;
                        sent.then(function (r) { if (!r || !r.ok) delete _bsAnswered[akey]; },
                                  function () { delete _bsAnswered[akey]; });
                    }
                }
                if (bs.sunkAll && !(bs.reveal && bs.reveal[seat]) && secret.salt) {
                    _gameMove(room, g, 'v:' + secret.salt + ':' + secret.board);
                }
            });
        });
    }

    window.ChatPage = {
        // app-wide (core.js routes the socket pushes here; any page can
        // message a user)
        messageUser: messageUser, openChat: openChat,
        onRoomMessages: onRoomMessages, onUnread: onUnread, onRoomProtocol: onRoomProtocol,
        // the React chat page (webui/src/routes/chat) tells chat.js what only
        // a page knows: the room badge is read, who we are (renderRich marks an
        // @mention of us), and the room we're in (now-playing presence)
        markRoomSeen: markRoomSeen,
        setSelfName: function (n) { if (n) state.selfName = String(n); },
        setRoom: function (room, canSend, viewing) {
            state.room = room ? String(room) : null;
            state.canSend = !!(room && canSend);
            state.viewing = !!(room && viewing);
        },
        // while the page is up it handles its room's bus; off it, chat.js does.
        // leaving the page (from a DM too) goes back to following the last
        // room: presence and its bus, as before the page was opened
        setPageUp: function (up) {
            state.pageUp = !!up;
            // up: no view yet (it boots), so the bus stays ours until the
            // page's first setRoom says it shows the room
            state.viewing = up ? false : !!state.room;
        },
        // a share offered to us while the page was away, for the page to show
        takePendingShare: takePendingShare,
        // ...and draws its messages, cards and emoji with chat.js's own
        // renderers, so the escaping contract lives in one place
        // (tests/js/chat_render_harness.mjs)
        renderRich: renderRich, renderPlain: renderPlain,
        fileCardHtml: function (m) { return _fileCardHtml(m); },
        npCardHtml: function (m) {
            var np = m.np || _extractNpFromText(m.message);
            return np && np.t ? _nowPlayingCardHtml(m, np) : null;
        },
        wantCardHtml: function (m) {
            var w = m.want || _extractWantFromText(m.message);
            return w && w.t ? _wantedCardHtml(m, w) : null;
        },
        overlayCardHtml: function (m) {
            return m.overlay && m.overlay.n ? _overlayCardHtml(m) : null;
        },
        musicCardAction: _musicCardAction,
        embedAction: _embedAction,
        // the page hands its bus log to the card builders (a wanted card's
        // "offered by" / "fulfilled by" badge)
        setProtocolLog: function (log) { state.protocolLog = Array.isArray(log) ? log : []; },
        // "add to my overlays" on a shared template card: the card builder
        // registered the template, so it's one POST
        adoptOverlay: _adoptSharedOverlay,
        ping: function () { _chatPing(); },
        emoji: {
            map: EMOJI, cats: EMOJI_CATS, animated: ANIMATED_EMOJI,
            search: _searchEmojis, recent: _getRecentEmojis,
            pushRecent: _pushRecentEmoji, staticUrl: _animEmojiStaticUrl,
        },
    };
})();
