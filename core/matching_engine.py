from typing import List, Optional, Dict, Any, Tuple
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from unidecode import unidecode
from core import acceleration
from utils.logging_config import get_logger
from core.settings import config_manager

from core.spotify_client import Track as SpotifyTrack
from core.media_server.types import TrackInfo
# TrackResult / AlbumResult moved out of core.soulseek_client into the
# neutral download_plugins package (download PR's Gap 1 lift). Import
# from the new location.
from core.download_plugins.types import TrackResult, AlbumResult
# Pure text helpers, no cycle back here (core.text imports only core.text).
from core.text.normalize import spell_out_umlauts
from core.text.source_title import strip_artist_prefix
from core.imports.context import is_placeholder_album
from core.matching.artist_aliases import symbol_name_in, symbol_names_match
from core.matching.script_compat import has_strong_nonlatin, is_cross_script_mismatch
from core.imports.reassign_album import is_placeholder_title
from core.text.title_match import (
    another_number,
    bare_name,
    is_trailing_version_qualifier,
    numbers_conflict,
    strip_with_credits,
    titles_plausibly_same,
)
from core.text.track_prefix import strip_track_prefix


logger = get_logger("matching_engine")

# Compact Traditional -> Simplified Chinese folding table for CJK matching & search (#2249).
# If `opencc` is installed, it is used first; this built-in table covers the most common
# Traditional characters encountered in CJK music metadata with zero extra dependencies.
_TRAD_TO_SIMP_TABLE = str.maketrans({
    '無': '无', '變': '变', '臨': '临', '燈': '灯', '愛': '爱', '夢': '梦', '風': '风',
    '雲': '云', '華': '华', '樂': '乐', '國': '国', '時': '时', '間': '间', '門': '门',
    '開': '开', '關': '关', '聲': '声', '聽': '听', '見': '见', '說': '说', '話': '话',
    '語': '语', '詞': '词', '詩': '诗', '書': '书', '畫': '画', '點': '点', '線': '线',
    '體': '体', '實': '实', '現': '现', '當': '当', '經': '经', '過': '过', '來': '来',
    '動': '动', '運': '运', '轉': '转', '傳': '传', '統': '统', '紀': '纪', '錄': '录',
    '選': '选', '擇': '择', '錯': '错', '對': '对', '與': '与', '為': '为', '從': '从',
    '進': '进', '還': '还', '這': '这', '個': '个', '們': '们', '後': '后', '裡': '里',
    '邊': '边', '頭': '头', '發': '发', '覺': '觉', '會': '会', '讓': '让', '給': '给',
    '紅': '红', '藍': '蓝', '綠': '绿', '黃': '黄', '銀': '银', '鐵': '铁', '鋼': '钢',
    '電': '电', '腦': '脑', '機': '机', '車': '车', '飛': '飞', '鳥': '鸟', '魚': '鱼',
    '龍': '龙', '鳳': '凤', '馬': '马', '貓': '猫', '雙': '双', '單': '单', '萬': '万',
    '億': '亿', '歲': '岁', '節': '节', '氣': '气', '淚': '泪', '淵': '渊', '島': '岛',
    '嶺': '岭', '嵐': '岚', '櫻': '樱', '葉': '叶', '藥': '药', '劍': '剑', '戰': '战',
    '勝': '胜', '敗': '败', '傷': '伤', '歸': '归', '離': '离', '別': '别', '戀': '恋',
    '憶': '忆', '願': '愿', '嘆': '叹', '響': '响', '韻': '韵', '調': '调', '號': '号',
    '題': '题', '場': '场', '廣': '广', '廳': '厅', '館': '馆', '園': '园', '鄉': '乡',
    '鄰': '邻', '遠': '远', '連': '连', '達': '达', '遊': '游', '戲': '戏', '劇': '剧',
    '鏡': '镜', '鐘': '钟', '鑰': '钥', '鎖': '锁', '階': '阶', '陽': '阳', '陰': '阴',
    '隊': '队', '險': '险', '隨': '随', '隱': '隐', '霧': '雾', '靜': '静', '顏': '颜',
    '類': '类', '飄': '飘', '飲': '饮', '飯': '饭', '餘': '余', '騎': '骑', '騙': '骗',
    '驚': '惊', '鳴': '鸣', '麗': '丽', '齊': '齐', '齒': '齿', '齡': '龄', '長': '长',
    '東': '东', '買': '买', '賣': '卖', '亞': '亚', '產': '产', '親': '亲', '僅': '仅',
    '優': '优', '偽': '伪', '價': '价', '儀': '仪', '償': '偿', '儲': '储', '兒': '儿',
    '兩': '两', '冊': '册', '寫': '写', '軍': '军', '農': '农', '決': '决', '凍': '冻',
    '淨': '净', '涼': '凉', '準': '准', '擊': '击', '創': '创', '劉': '刘', '勢': '势',
    '勵': '励', '勸': '劝', '區': '区', '醫': '医', '協': '协', '衛': '卫', '卻': '却',
    '廠': '厂', '歷': '历', '壓': '压', '厭': '厌', '參': '参', '叢': '丛', '團': '团',
    '圍': '围', '圓': '圆', '圖': '图', '聖': '圣', '執': '执', '堅': '坚', '報': '报',
    '塊': '块', '塵': '尘', '壞': '坏', '壯': '壮', '壺': '壶', '夠': '够', '奪': '夺',
    '奮': '奋', '獎': '奖', '奧': '奥', '學': '学', '寧': '宁', '寶': '宝', '導': '导',
    '將': '将', '專': '专', '尋': '寻', '層': '层', '屬': '属', '崗': '岗', '峽': '峡',
    '帶': '带', '師': '师', '帳': '帐', '幣': '币', '幫': '帮', '幹': '干', '慶': '庆',
    '應': '应', '廢': '废', '張': '张', '強': '强', '彈': '弹', '彎': '弯', '總': '总',
    '懸': '悬', '戶': '户', '擁': '拥', '擔': '担', '據': '据', '擠': '挤', '擬': '拟',
    '擴': '扩', '攝': '摄', '擺': '摆', '斷': '断', '舊': '旧', '曉': '晓', '極': '极',
    '榮': '荣', '構': '构', '槍': '枪', '樣': '样', '標': '标', '樹': '树', '橋': '桥',
    '權': '权', '歡': '欢', '殘': '残', '殺': '杀', '漢': '汉', '漲': '涨', '漸': '渐',
    '潔': '洁', '潛': '潜', '濁': '浊', '濃': '浓', '濟': '济', '濤': '涛', '灣': '湾',
    '滅': '灭', '靈': '灵', '燦': '灿', '爛': '烂', '爭': '争', '爾': '尔', '牆': '墙',
    '獨': '独', '獄': '狱', '獵': '猎', '獸': '兽', '獻': '献', '環': '环', '異': '异',
    '瘋': '疯', '盡': '尽', '監': '监', '盤': '盘', '盧': '卢', '眾': '众', '確': '确',
    '碼': '码', '禮': '礼', '稱': '称', '種': '种', '積': '积', '穩': '稳', '競': '竞',
    '筆': '笔', '築': '筑', '簡': '简', '簽': '签', '籃': '篮', '約': '约', '級': '级',
    '純': '纯', '紙': '纸', '紛': '纷', '細': '细', '終': '终', '組': '组', '結': '结',
    '絕': '绝', '絡': '络', '絲': '丝', '綜': '综', '維': '维', '網': '网', '緊': '紧',
    '緒': '绪', '緣': '缘', '編': '编', '緩': '缓', '練': '练', '織': '织', '繞': '绕',
    '繪': '绘', '繼': '继', '續': '续', '羅': '罗', '罰': '罚', '義': '义', '習': '习',
    '聞': '闻', '聯': '联', '聰': '聪', '職': '职', '肅': '肃', '脈': '脉', '腳': '脚',
    '脫': '脱', '臉': '脸', '騰': '腾', '臺': '台', '興': '兴', '舉': '举', '艦': '舰',
    '著': '着', '藝': '艺', '蘇': '苏', '蘭': '兰', '處': '处', '虛': '虚', '虧': '亏',
    '蟲': '虫', '術': '术', '衝': '冲', '補': '补', '裝': '装', '製': '制', '複': '复',
    '襲': '袭', '規': '规', '視': '视', '覽': '览', '觀': '观', '觸': '触', '計': '计',
    '訂': '订', '訊': '讯', '討': '讨', '訓': '训', '託': '托', '記': '记', '訪': '访',
    '設': '设', '許': '许', '訴': '诉', '診': '诊', '評': '评', '詢': '询', '試': '试',
    '該': '该', '詳': '详', '誇': '夸', '認': '认', '誕': '诞', '誘': '诱', '誠': '诚',
    '誤': '误', '誰': '谁', '課': '课', '談': '谈', '請': '请', '論': '论', '諸': '诸',
    '諾': '诺', '謀': '谋', '謂': '谓', '謎': '谜', '講': '讲', '謝': '谢', '證': '证',
    '識': '识', '譜': '谱', '譯': '译', '議': '议', '護': '护', '譽': '誉', '讀': '读',
    '讚': '赞', '貝': '贝', '貞': '贞', '負': '负', '財': '财', '貢': '贡', '貧': '贫',
    '貨': '货', '貪': '贪', '貫': '贯', '責': '责', '貴': '贵', '貸': '贷', '費': '费',
    '貼': '贴', '賀': '贺', '資': '资', '賓': '宾', '賜': '赐', '賞': '赏', '賠': '赔',
    '賢': '贤', '賦': '赋', '質': '质', '賭': '赌', '賴': '赖', '賺': '赚', '購': '购',
    '賽': '赛', '贊': '赞', '贈': '赠', '贏': '赢', '趕': '赶', '趙': '赵', '趨': '趋',
    '躍': '跃', '軌': '轨', '軒': '轩', '軟': '软', '較': '较', '載': '载', '輔': '辅',
    '輕': '轻', '輛': '辆', '輝': '辉', '輩': '辈', '輪': '轮', '輯': '辑', '輸': '输',
    '轟': '轰', '辭': '辞', '辯': '辩', '邁': '迈', '違': '违', '遲': '迟', '適': '适',
    '遺': '遗', '遙': '遥', '鄧': '邓', '郵': '邮', '鄭': '郑', '釋': '释', '針': '针',
    '釣': '钓', '鈴': '铃', '鋪': '铺', '銷': '销', '鋒': '锋', '錢': '钱', '錦': '锦',
    '鍵': '键', '鍾': '钟', '鎮': '镇', '鑑': '鉴', '閃': '闪', '閉': '闭', '問': '问',
    '閒': '闲', '悶': '闷', '閣': '阁', '閱': '阅', '闡': '阐', '陣': '阵', '際': '际',
    '陸': '陆', '陳': '陈', '難': '难', '頁': '页', '頂': '顶', '項': '项', '順': '顺',
    '須': '须', '預': '预', '頑': '顽', '頓': '顿', '領': '领', '頻': '频', '顆': '颗',
    '顛': '颠', '顧': '顾', '顯': '显', '飾': '饰', '養': '养', '駐': '驻', '駕': '驾',
    '駛': '驶', '騷': '骚', '驅': '驱', '驗': '验', '髮': '发', '鬆': '松', '鬧': '闹',
    '鬱': '郁', '魯': '鲁', '鮮': '鲜', '鴨': '鸭', '鴻': '鸿', '鵝': '鹅', '鷹': '鹰',
    '鹽': '盐', '麥': '麦', '麵': '面', '黨': '党', '龜': '龟',
})
_OPENCC_T2S = None


def _fold_traditional_chinese(text: str) -> str:
    """Fold Traditional Chinese characters to Simplified for matching & query variants (#2249)."""
    global _OPENCC_T2S
    if not text:
        return text
    if _OPENCC_T2S is None:
        try:
            import opencc  # type: ignore
            _OPENCC_T2S = opencc.OpenCC('t2s')
        except Exception:
            _OPENCC_T2S = False
    if _OPENCC_T2S:
        try:
            return _OPENCC_T2S.convert(text)
        except Exception:  # noqa: BLE001, S110 - opencc failing falls back to the table below
            pass
    return text.translate(_TRAD_TO_SIMP_TABLE)


def _collapse_spaced_characters(title: str) -> Optional[str]:
    """Collapse stylized single-character-spaced titles like 'モ　ミ　ア　ゲ' -> 'モミアゲ' (#2248)."""
    if not title:
        return None
    core = re.split(r'\s+(?:feat\.?|ft\.?)\s+|\s*[\(\[]|\s+-\s+', title.strip(), maxsplit=1, flags=re.IGNORECASE)[0].strip()
    tokens = [t for t in re.split(r'[\s\u3000]+', core) if t]
    if len(tokens) >= 4 and sum(1 for t in tokens if len(t) == 1) >= max(4, int(len(tokens) * 0.8)):
        return ''.join(tokens)
    return None


_KANA_RE = re.compile(r'[\u3040-\u30ff\uff66-\uff9f]')
# Han ideographs (and radicals, extension A) and Hangul: unidecode turns these into
# pinyin / Korean romanization, which is wrong for Japanese names.
_NON_KANA_CJK_RE = re.compile(r'[\u2e80-\u2fdf\u3400-\u9fff\uf900-\ufaff\uac00-\ud7af]')


def _romanize_kana_only(text: str) -> Optional[str]:
    """Romanize a kana-only string for artist comparison (#2392).

    Returns None unless the text has kana and nothing else that would go through
    pinyin: a name with any kanji or hangul is left alone.
    """
    if not text:
        return None
    text = unicodedata.normalize('NFKC', text)
    if not _KANA_RE.search(text) or _NON_KANA_CJK_RE.search(text):
        return None
    romaji = unidecode(text).lower()
    romaji = re.sub(r'[._/\\&:\-]', ' ', romaji)
    romaji = re.sub(r'[^a-z0-9\s$]', '', romaji)
    return re.sub(r'\s+', ' ', romaji).strip() or None


def _raw_short_title(title: str) -> str:
    """Shorten a title (drop trailing ' - ...', '(...)', '[...]', 'feat. ...') while preserving its
    original non-Latin script (#2248)."""
    if not title:
        return ""
    s = title.strip()
    s = re.sub(r'\s+(?:feat\.?|ft\.?)\s+.*$', '', s, flags=re.IGNORECASE).strip()
    s = re.sub(r'\s*[\(\[].*?[\)\]]', '', s).strip()
    if ' - ' in s:
        head, tail = s.split(' - ', 1)
        tail_l = tail.lower()
        keep = ('remix', 'mix', 'edit', 'acoustic', 'live', 'instrumental', 'slowed', 'sped up')
        if head.strip() and not any(k in tail_l for k in keep):
            s = head.strip()
    return s.strip(' -–—')

@dataclass
class MatchResult:
    spotify_track: SpotifyTrack
    plex_track: Optional[TrackInfo]
    confidence: float
    match_type: str
    # The bar a resolved track must clear to count as matched. Callers whose
    # finder already accepted a lower confidence (playlist sync's db lookup
    # runs at 0.7 — the app-wide "you own this" bar) pass their own threshold,
    # otherwise a 0.70-0.79 match resolves to a live server track yet still
    # counts unmatched: wishlisted AND never added to the playlist (#1047).
    match_threshold: float = 0.8

    @property
    def is_match(self) -> bool:
        return self.plex_track is not None and self.confidence >= self.match_threshold

_DIFFERENT_VERSION_KEYWORDS = [
    'remix', 'mix', 'rmx',  # Remixes (different song)
    'live', 'live at', 'live from',  # Live versions (different recording)
    'acoustic', 'unplugged',  # Acoustic versions (different arrangement)
    'slowed', 'reverb', 'sped up', 'speed up',  # TikTok edits (different)
    'radio edit', 'radio version',  # Radio edits (different cut)
    'single edit',  # Single edits (different cut)
    'album edit',  # Album edits (different cut)
    'instrumental', 'karaoke', 'off vocal',  # Instrumental (different)
    'extended', 'extended version',  # Extended (different length)
    'demo', 'rough cut',  # Demos (different recording)
]
# (keyword, compiled word-bounded pattern), in list order — order matters for
# the strip step, which is why this is a list and not a dict
_VERSION_KEYWORD_PATTERNS = [
    (kw, re.compile(r'\b' + re.escape(kw) + r'\b')) for kw in _DIFFERENT_VERSION_KEYWORDS
]


@lru_cache(maxsize=262144)
def _similarity_score_cached_pair(str1: str, str2: str) -> float:
    return _SIMILARITY_ENGINE._similarity_score_uncached(str1, str2)


def _similarity_score_cached(engine, str1: str, str2: str) -> float:
    global _SIMILARITY_ENGINE
    if _SIMILARITY_ENGINE is None:
        _SIMILARITY_ENGINE = engine
    return _similarity_score_cached_pair(str1, str2)


_SIMILARITY_ENGINE = None


#: "03. Song", "03 Song", "3 - Song": the place in somebody's playlist. "99 Problems" is a name
_UPLOAD_NUMBER = re.compile(r'^\s*(?:0\d\s*[.)-]?\s+|\d{1,2}\s*[.)]\s+|\d{1,2}\s+-\s+)')
_UPLOAD_NOISE = re.compile(r'\b(?:[48]k|\d{3,4}p|hd|hq)\b', re.IGNORECASE)
#: "I. Allegro con brio"
_MOVEMENT_NUMBER = re.compile(r'^\s*(?:[ivxl]+|\d+)\.\s+', re.IGNORECASE)


class MusicMatchingEngine:
    def __init__(self):
        # Conservative title patterns - only remove clear noise, preserve meaningful differences like remixes
        self.title_patterns = [
            # Only remove explicit/clean markers - preserve remixes, versions, and content after hyphens
            r'\s*\(explicit\)',
            r'\s*\(clean\)',
            # Parenthesized featuring (must come before space-based patterns)
            r'\s*\(feat\.?[^)]*\)',
            r'\s*\(ft\.?[^)]*\)',
            r'\s*\(featuring[^)]*\)',
            # and in square ones: "[feat. X]" was searched as "featured X" (#3033)
            r'\s*\[\s*(?:feat|ft|featuring)\b[^\]]*\]',
            # Space-based featuring (catches "Title feat. Artist" without parens)
            r'\sfeat\.?.*',
            r'\sft\.?.*',
            r'\sfeaturing.*'
        ]
        
        self.artist_patterns = [
            # Only remove featured artists, not parts of main artist names
            r'\s*feat\..*',
            r'\s*ft\..*',
            r'\s*featuring.*',
            # REMOVED: r'\s*&.*' - This breaks "Daryl Hall & John Oates", "Blood & Water"
            # REMOVED: r'\s*and.*' - This breaks artist names with "and"  
            # REMOVED: r',.*' - This can break legitimate artist names with commas
        ]
    
        self.derivative_artist_keywords = [
            'tribute', 'tribute band', 'cover', 'covers', 'cover band',
            'karaoke', 'orchestra', 'orchestral', 'salute', 'parody',
            'soundalike', 'instrumental', 'backing track', 'backing band'
        ]
    
    def has_derivative_artist_mismatch(self, src_artist: str, cand_artist: str) -> bool:
        """Detect if candidate artist contains derivative indicators (tribute, cover, etc.)
        that are not present in the source artist."""
        if not cand_artist:
            return False
        src_lower = src_artist.lower() if src_artist else ""
        cand_lower = cand_artist.lower()
        for kw in self.derivative_artist_keywords:
            if re.search(r'\b' + re.escape(kw) + r'\b', cand_lower):
                if not re.search(r'\b' + re.escape(kw) + r'\b', src_lower):
                    return True
        return False

    # Two sides of a comparison are changed alike, so nothing is lost there. A
    # search has only one side: these two are switched for its text (#2958).
    _fold_chinese = True   # 葉 -> 叶, for a Traditional name filed as Simplified
    _keep_in_words = ''    # characters kept inside a word: "M@GICAL", "A*wy"

    def _search_writer(self, track):
        """this engine, set to write search text for ``track``. Peers match
        words as they are written, so "M@GICAL" isn't sent as "mgical", and a
        Japanese song's kanji aren't sent in their Chinese form."""
        import copy
        writer = copy.copy(self)
        names = [getattr(track, key, None) for key in ('name', 'album', 'album_name', 'album_title')]
        names += list(getattr(track, 'artists', None) or [])
        writer._fold_chinese = not any(isinstance(n, str) and _KANA_RE.search(n) for n in names)
        writer._keep_in_words = '@*'
        return writer

    def normalize_many(self, texts):
        """Normalize a sequence in order, preserving the Unicode and search rules."""
        batch = getattr(acceleration.native, "normalize_batch", None)
        if batch is None or self._keep_in_words or not isinstance(texts, (tuple, list)) or len(texts) < 16:
            return [self.normalize_string(t) for t in texts]
        out = []
        for at in range(0, len(texts), 128):
            part = texts[at:at + 128]
            try:
                values = batch(part)
            except (TypeError, UnicodeEncodeError):
                values = [None] * len(part)
            for i, value in enumerate(values):
                if value is None:
                    values[i] = self.normalize_string(part[i])
            out.extend(values)
        return out

    def normalize_string(self, text: str) -> str:
        """
        Normalizes string by handling common stylizations, converting to ASCII,
        lowercasing, and replacing separators with spaces.
        """
        if not text:
            return ""
        if acceleration.native is not None and not self._keep_in_words and type(text) is str and text.isascii():
            normalized = acceleration.native.normalize_ascii(text)
            if normalized is not None:
                return normalized

        # Handle Korn/KoЯn variations - both uppercase Я (U+042F) and lowercase я (U+044F)
        char_map = {
            'Я': 'R',  # Cyrillic 'Ya' to 'R'
            'я': 'r',  # Lowercase Cyrillic 'ya' to 'r'
        }

        # Apply the character replacements before other normalization steps
        for original, replacement in char_map.items():
            text = text.replace(original, replacement)

        # #2352: NFKC-fold fullwidth / halfwidth forms (U+FF00–U+FFEF, e.g. fullwidth
        # Latin 'ｎｕｎｕ' -> 'nunu', halfwidth katakana -> fullwidth katakana) and
        # ideographic spaces (U+3000 -> ' ') before CJK detection so fullwidth Latin
        # artist/title names match their ASCII equivalents.
        if '\u3000' in text:
            text = text.replace('\u3000', ' ')
        text = re.sub(r'[\uff00-\uffef]+', lambda m: unicodedata.normalize('NFKC', m.group()), text)

        # Skip unidecode for CJK text — it converts Japanese kanji to Chinese pinyin,
        # producing gibberish like "tvanimedei" for "命の灯火". Preserve original characters
        # so Soulseek searches use the real title. Only apply unidecode to non-CJK text.
        # Issue #722 — flag CJK presence here so the alphanumeric strip
        # below preserves CJK ranges instead of nuking them. Pre-fix the
        # strip pattern ``[^a-z0-9\s$]`` deleted every CJK character,
        # which left every Japanese title normalised to ``''``. Two empty
        # strings produce 0.0 title similarity, the matcher fell back to
        # duration+artist alone, and multiple iTunes tracks mapped to the
        # same Tidal candidate, so the user got duplicate downloads under
        # different track positions.
        has_cjk = any(
            '\u2e80' <= c <= '\u9fff'  # CJK Unified Ideographs + radicals
            or '\u3040' <= c <= '\u30ff'  # Hiragana + Katakana
            or '\uff00' <= c <= '\uffef'  # Halfwidth / Fullwidth forms
            or '\uac00' <= c <= '\ud7af'  # Hangul syllables
            for c in text
        )
        if has_cjk:
            # CJK detected: fold Traditional -> Simplified Chinese (#2249) and keep CJK
            # characters intact while transliterating non-CJK spans around them (#2246).
            if self._fold_chinese:
                text = _fold_traditional_chinese(text)
            text = re.sub(
                r'[^\u2e80-\u9fff\u3040-\u30ff\uff00-\uffef\uac00-\ud7af]+',
                lambda m: unidecode(m.group()),
                text,
            ).lower()
        else:
            text = unidecode(text)
            text = text.lower()
        
        # Expand specific abbreviations for better matching
        abbreviation_map = {
            r'\bpt\.': 'part',      # "pt." → "part"
            r'\bvol\.': 'volume',   # "vol." → "volume"
            r'\bfeat\.': 'featured' # "feat." → "featured"
            # Removed "ft." → "featured" (ambiguous: could be "feet" in measurements)
        }
        
        for pattern, replacement in abbreviation_map.items():
            text = re.sub(pattern, replacement, text)
        
        # --- IMPROVEMENT V4 ---
        # The user correctly pointed out that replacing '$' with 's' was incorrect
        # as it breaks searching for stylized names like A$AP Rocky.
        # The new approach is to PRESERVE the '$' symbol during normalization.
        
        # Replace common separators with spaces to preserve word boundaries.
        # Include hyphen in separator replacement for artist names like "AC/DC" vs "AC-DC"
        # Include '&' so "Pig&Dan" becomes "Pig Dan" (matches "Pig & Dan" on Soulseek)
        # Include ':' so "T:T" becomes "T T" (matches "T_T" stored with underscores on Soulseek)
        text = re.sub(r'[._/\\&:\-]', ' ', text)

        kept = re.escape(self._keep_in_words)
        if kept:
            # at the edge of a word it is a wildcard or a mention, not a letter
            text = re.sub(rf'(?<!\w)[{kept}]+|[{kept}]+(?!\w)', ' ', text)

        # Keep alphanumeric characters, spaces, AND the '$' sign.
        # When CJK was detected upstream, also preserve CJK Unified
        # Ideographs / Hiragana / Katakana / Hangul / Halfwidth-Fullwidth
        # ranges so Japanese / Chinese / Korean titles produce a
        # comparable normalised form instead of an empty string.
        if has_cjk:
            text = re.sub(
                rf'[^a-z0-9\s${kept}\u2e80-\u9fff\u3040-\u30ff\uff00-\uffef\uac00-\ud7af]',
                '', text,
            )
        else:
            text = re.sub(rf'[^a-z0-9\s${kept}]', '', text)
        
        # Consolidate multiple spaces into one
        text = re.sub(r'\s+', ' ', text).strip()
        
        return text
    
    def get_core_string(self, text: str) -> str:
        """Returns a 'core' version of a string with only letters and numbers for a strict comparison.

        Letters of every script: normalize_string keeps Japanese, Chinese and
        Korean as they are, and with only a-z0-9 kept "魔法少女A" and "別の歌A"
        were both "a", two different songs matching at 0.99."""
        if not text:
            return ""
        # Use normalize_string first to get abbreviation expansion, then strip to core
        normalized = self.normalize_string(unicodedata.normalize('NFC', text))
        return re.sub(r'[\W_]+', '', normalized)

    def clean_title(self, title: str) -> str:
        """Cleans title by removing common extra info using regex for fuzzy matching."""
        cleaned = strip_with_credits(title)
        
        for pattern in self.title_patterns:
            cleaned = re.sub(pattern, '', cleaned, flags=re.IGNORECASE).strip()
        
        return self.normalize_string(cleaned)
    
    def clean_artist(self, artist: str) -> str:
        """Cleans artist name by removing featured artists and other noise."""
        cleaned = artist
        
        for pattern in self.artist_patterns:
            cleaned = re.sub(pattern, '', cleaned, flags=re.IGNORECASE).strip()
        
        return self.normalize_string(cleaned)
    
    def album_field_match(self, wanted_album, candidate_album) -> float:
        """album bonus for a hit that names its album in a field, not a folder.

        both sides go through clean_album_name, so a subtitle drops on each
        ('Timeless - The All-Time Greatest Hits' is 'timeless'). same scale as
        the folder check: 0.10 strong, 0.03 partial, 0 otherwise (#1866)."""
        wanted = self.clean_album_name(wanted_album or '')
        got = self.clean_album_name(candidate_album or '')
        if not wanted or not got:
            return 0.0
        # 'Group Therapy 696' is another release, not a near miss (#2134)
        if numbers_conflict(wanted_album or '', candidate_album or ''):
            return 0.0
        sim = acceleration.ratio(wanted, got)
        if sim >= 0.85:
            return 0.10
        if sim >= 0.60:
            return 0.03
        return 0.0

    def clean_album_name(self, album_name: str) -> str:
        """Clean album name by removing version info, deluxe editions, etc."""
        if not album_name:
            return ""
        
        cleaned = album_name
        
        # Common album suffixes to remove
        album_patterns = [
            # Add pattern to remove trailing info after a hyphen, common for remasters/editions.
            r'\s-\s.*',
            r'\s*\(deluxe\s*edition?\)',
            r'\s*\(expanded\s*edition?\)',
            r'\s*\(platinum\s*edition?\)',  # Fix for "Fearless (Platinum Edition)"
            r'\s*\(remastered?\)',
            r'\s*\(remaster\)',
            r'\s*\(anniversary\s*edition?\)',
            r'\s*\(special\s*edition?\)',
            r'\s*\(bonus\s*track\s*version\)',
            r'\s*\(.*version\)',  # Covers "Taylor's Version", "Radio Version", etc.
            r'\s*\[deluxe\]',
            r'\s*\[remastered?\]',
            r'\s*\[.*version\]',
            r'\s*-\s*deluxe',
            r'\s*-\s*platinum\s*edition?',  # Handle "Album - Platinum Edition"
            r'\s*-\s*remastered?',
            r'\s+platinum\s*edition?$',  # Handle "Album Platinum Edition" at end
            r'\s*\d{4}\s*remaster',  # Year remaster
            r'\s*\(\d{4}\s*remaster\)'
        ]
        
        for pattern in album_patterns:
            cleaned = re.sub(pattern, '', cleaned, flags=re.IGNORECASE).strip()
        
        return self.normalize_string(cleaned)
    
    def similarity_score(self, str1: str, str2: str) -> float:
        """cached front for _similarity_score_uncached: pure on its inputs, and
        the pool matcher asks for the same pairs over and over (the search
        title's raw and cleaned forms are often the same string)."""
        return _similarity_score_cached(self, str1, str2)

    def _similarity_score_uncached(self, str1: str, str2: str) -> float:
        """
        Calculates similarity score between two strings with STRICT version handling.

        IMPORTANT: Different versions (remix, live, acoustic) should NOT match the original.
        This prevents false positives during sync where "Song Title (Remix)" matches "Song Title".
        """
        if not str1 or not str2:
            return 0.0

        # Exact match - highest score
        if str1 == str2:
            return 1.0

        # Standard similarity
        standard_ratio = acceleration.ratio(str1, str2)

        # numbers name the release or part: 'group therapy 638' is not
        # 'group therapy 160' however alike the letters are. same 0.30 as a
        # version mismatch, so title + artist stays under every threshold (#2134)
        if numbers_conflict(str1, str2):
            return min(standard_ratio, 0.30)

        # Version vocabulary, shared by the prefix check and the divergent
        # check below.
        remaster_keywords = ['remaster', 'remastered']
        different_version_keywords = _DIFFERENT_VERSION_KEYWORDS

        # STRICT VERSION CHECKING: Different versions should score LOW
        # This prevents "Song Title" from matching "Song Title (Remix)" during sync
        shorter, longer = (str1, str2) if len(str1) <= len(str2) else (str2, str1)

        # If the shorter string is at the start of the longer string
        if longer.startswith(shorter):
            # Extract the extra content
            extra_content = longer[len(shorter):].strip()

            # Normalize extra content for comparison
            extra_normalized = extra_content.lower().strip(' -()[]')

            # Check for remasters first - apply light penalty (might still match)
            # ...unless the extra also names another recording. "Hotel
            # California - Live; 1994 Remaster" is a live cut that was later
            # remastered, and the remaster word alone made it 0.75, a match
            # for the studio track: owning one counted as owning the other.
            _another_recording = any(
                re.search(r'\b' + re.escape(k) + r'\b', extra_normalized)
                for k in different_version_keywords)
            for keyword in remaster_keywords:
                if keyword in extra_normalized and not _another_recording:
                    # Light penalty for remasters (same song, different mastering)
                    # 0.75 = 75% match - likely still matches with 0.70 threshold
                    # With 50/50 title/artist split: 0.75 * 0.5 + 1.0 * 0.5 = 0.875 > 0.7 threshold
                    logger.debug(f"Remaster detected: '{str1}' vs '{str2}' (keyword: '{keyword}') - applying light penalty")
                    return 0.75

            # Check for different versions - apply heavy penalty (won't match)
            for keyword in different_version_keywords:
                if keyword in extra_normalized:
                    # Heavy penalty for different versions (remix, live, acoustic, etc.)
                    # 0.3 = 30% match - low enough to fail the 0.7 threshold
                    # With 50/50 title/artist split: 0.3 * 0.5 + 1.0 * 0.5 = 0.65 < 0.7 threshold
                    logger.debug(f"Version mismatch detected: '{str1}' vs '{str2}' (keyword: '{keyword}') - applying heavy penalty")
                    return 0.30

        # STRICT VERSION CHECKING (divergent case): two DIFFERENT versions of
        # the same base — e.g. "Song (Shazam Remix)" vs "Song (southstar
        # Remix)", or "...live at pukkelpop" vs "...live at wembley". Both
        # carry a version descriptor, so neither is a prefix of the other and
        # the prefix check above misses them; the raw ratio then stays high off
        # the shared base. Without this, when the requested version is absent a
        # different cut of the same song can outscore the threshold and get
        # downloaded. A correct same-version match is identical after
        # normalisation and already returned 1.0 above, so a both-versioned
        # pair that survives to here with high base overlap is a genuinely
        # different cut. (Remasters are intentionally excluded — the prefix
        # branch gives them the lenient 0.75 so re-mastered cuts still match.)
        # the per-keyword patterns are compiled once at import: building and
        # escaping ~20 of them per comparison was most of the scorer's time in
        # a pool match (PERF_REVIEW item 3). same keywords, same word-bounded
        # search, same set semantics.
        def _versions_in(s: str) -> frozenset:
            return frozenset(kw for kw, rx in _VERSION_KEYWORD_PATTERNS if rx.search(s))

        # nothing below applies under 0.5, so don't scan for versions unless it can matter
        if standard_ratio >= 0.5:
            v1, v2 = _versions_in(str1), _versions_in(str2)
        else:
            v1 = v2 = frozenset()
        if v1 and v2 and standard_ratio >= 0.5:
            # Strip the version words; what remains is base + distinguishing
            # descriptor (remixer / performance / year).
            def _strip_versions(s: str) -> str:
                for _kw, rx in _VERSION_KEYWORD_PATTERNS:
                    s = rx.sub(' ', s)
                # A "(live)" vs "- live" difference is the SAME version formatted
                # differently — the source often uses a dash where the metadata
                # uses parentheses (lilbob5769). Normalise the wrapping punctuation
                # away so only a GENUINE distinguishing token (venue / remixer /
                # year) can trip the divergent-version penalty below. Without this,
                # stripping just the version word left "song ()" vs "song -", which
                # compared unequal and wrongly blocked the match.
                s = re.sub(r'[()\[\]\-]', ' ', s)
                return re.sub(r'\s+', ' ', s).strip()

            if v1 != v2 or _strip_versions(str1) != _strip_versions(str2):
                logger.debug(
                    f"Divergent version detected: '{str1}' vs '{str2}' "
                    f"- applying heavy penalty")
                return 0.30

        return standard_ratio
    
    # words that make a folder a tribute or karaoke act's, not the artist's.
    # narrower than derivative_artist_keywords on purpose: this is read off a
    # folder name, where "orchestra", "covers" and "instrumental" are honest
    # album words ("S&M with the San Francisco Symphony Orchestra").
    _DERIVATIVE_ACT_WORDS = ('tribute', 'karaoke', 'soundalike', 'sound alike', 'cover band',
                             'backing track', 'backing tracks', 'salute to', 'parody',
                             'in the style of', 'made famous by', 'originally performed by')

    def _segment_is_derivative_act(self, artist_norm: str, segment_norm: str) -> bool:
        """a path segment that names the artist AND a tribute/karaoke word the
        artist's own name doesn't have"""
        if not artist_norm or not segment_norm:
            return False
        if not re.search(r'\b' + re.escape(artist_norm) + r'\b', segment_norm):
            return False
        return any(re.search(r'\b' + re.escape(word) + r'\b', segment_norm)
                   and not re.search(r'\b' + re.escape(word) + r'\b', artist_norm)
                   for word in self._DERIVATIVE_ACT_WORDS)

    @staticmethod
    def duration_is_another_recording(wanted_ms, candidate_ms) -> bool:
        """both lengths known, and the candidate is far shorter (a clip, an
        edit: over 15% and 10 seconds short) or far longer (an extended mix,
        a medley: over 25% and 30 seconds long)"""
        try:
            wanted, candidate = int(wanted_ms or 0), int(candidate_ms or 0)
        except (TypeError, ValueError):
            return False
        if wanted <= 0 or candidate <= 0:
            return False
        # a result whose length came in seconds (some callers and fixtures do
        # that) is read as seconds. a real ten-second clip of a song is still
        # caught: read either way it is nowhere near the length asked for.
        if candidate < 10_000 and wanted >= 30_000:
            candidate *= 1000
        diff = candidate - wanted
        if diff < 0:
            return -diff > max(10_000, 0.15 * wanted)
        return diff > max(30_000, 0.25 * wanted)

    def duration_similarity(self, duration1: Optional[int], duration2: Optional[int]) -> float:
        """Calculates similarity score based on track duration (in ms)."""
        if not duration1 or not duration2:
            return 0.5 # Neutral score if a duration is missing
        
        from core.matching.recording_length import same_length
        if same_length(duration1, duration2):
            return 1.0
        
        diff_ratio = abs(duration1 - duration2) / max(duration1, duration2)
        return max(0, 1.0 - diff_ratio * 5)

    def score_track_match(self, source_title: str, source_artists: List[str],
                          source_duration_ms: Optional[int], candidate_title: str,
                          candidate_artists: List[str], candidate_duration_ms: Optional[int]) -> Tuple[float, str]:
        """Generic track matching — same logic as calculate_match_confidence but type-agnostic.

        Works for any two tracks regardless of source (Spotify, iTunes, YouTube, Tidal, etc.).
        Uses clean_title/clean_artist for proper feat. stripping, core title fast path,
        duration similarity, and 60/30/10 weighted scoring.

        Returns (confidence, match_type) tuple.
        """
        # Catalogue rows and provider responses may omit the runtime. Use the
        # existing unknown-duration sentinel before comparisons or arithmetic.
        source_duration_ms = source_duration_ms or 0
        candidate_duration_ms = candidate_duration_ms or 0

        # --- Artist Scoring ---
        source_artists_cleaned = [(a, self.clean_artist(a)) for a in source_artists if a]

        best_artist_score = 0.0
        for raw_src_artist, src_artist in source_artists_cleaned:
            for raw_cand_artist in candidate_artists:
                if not raw_cand_artist:
                    continue

                # Check for derivative artist mismatch (e.g., "Queen Tribute" vs "Queen")
                if self.has_derivative_artist_mismatch(src_artist, raw_cand_artist):
                    score = 0.20
                    if score > best_artist_score:
                        best_artist_score = score
                    continue

                cand_artist_normalized = self.normalize_string(raw_cand_artist)
                cand_artist_cleaned = self.clean_artist(raw_cand_artist)

                # Exact match against whole candidate artist string
                if src_artist and (src_artist == cand_artist_cleaned or src_artist == cand_artist_normalized):
                    best_artist_score = 1.0
                    break

                # "!!!" cleans to nothing: compare it as it is written
                if symbol_names_match(raw_src_artist, raw_cand_artist):
                    best_artist_score = 1.0
                    break

                # Commas, slashes, ampersands and 'and' can belong to a band name.
                # Separate credits arrive as artist list entries; clean_artist handles feat.
                # Fuzzy similarity against full candidate artist
                score = self.similarity_score(src_artist, cand_artist_cleaned)
                if score > best_artist_score:
                    best_artist_score = score
            if best_artist_score >= 1.0:
                break
        artist_score = best_artist_score

        # Check for duration mismatch if both durations are known (> 0)
        has_durations = source_duration_ms > 0 and candidate_duration_ms > 0
        diff_ms = abs(source_duration_ms - candidate_duration_ms) if has_durations else 0
        max_duration = max(source_duration_ms, candidate_duration_ms) if has_durations else 1
        diff_ratio = diff_ms / max_duration if has_durations else 0.0
        significant_duration_mismatch = has_durations and diff_ms > 15000 and diff_ratio > 0.15

        # --- Priority 1: Core Title Match ---
        source_core_title = self.get_core_string(source_title)
        candidate_core_title = self.get_core_string(candidate_title)

        # Core title fast path requires compatible duration (cannot be a preview clip or mismatched cut)
        if source_core_title and source_core_title == candidate_core_title and not significant_duration_mismatch:
            if artist_score >= 0.75:
                confidence = 0.90 + (artist_score * 0.09)
                return confidence, "core_title_match"

        # --- Priority 2: Fuzzy Title Match ---
        source_title_cleaned = self.clean_title(_collapse_spaced_characters(source_title) or source_title)
        candidate_title_cleaned = self.clean_title(_collapse_spaced_characters(candidate_title) or candidate_title)

        title_score = self.similarity_score(source_title_cleaned, candidate_title_cleaned)
        # #2254: a suffix BOTH titles carry ("- Piano Version", "(Remastered)")
        # must never lift two different songs by one artist into a match:
        # "Mele Kalikimaka - Piano Version" vs "Someday At Christmas - Piano
        # Version" scored 0.80 on the shared words alone. so when both have a
        # suffix, the part before it is compared on its own and the lower
        # score counts.
        #
        # only then. the first cut of this also compared every pair's bare
        # letters and capped any title under 0.65, which undid clean_title:
        # "Stay (feat. Justin Bieber)" vs "Stay" fell from 1.00 to 0.55,
        # "Song 2 - 2012 Remaster" vs "Song 2" from 0.85 to 0.55, both under
        # the 0.70 a library match needs, so owned tracks read as missing.
        _suffix_split = r'\s+[-–—]\s+|\s*[\(\[]'
        _src_parts = re.split(_suffix_split, source_title.strip(), maxsplit=1)
        _cand_parts = re.split(_suffix_split, candidate_title.strip(), maxsplit=1)
        _bases_disagree = False
        if len(_src_parts) > 1 and len(_cand_parts) > 1:
            _src_base = self.normalize_string(_src_parts[0])
            _cand_base = self.normalize_string(_cand_parts[0])
            if _src_base and _cand_base:
                base_title_score = self.similarity_score(_src_base, _cand_base)
                title_score = min(title_score, base_title_score)
                _bases_disagree = base_title_score < 0.65
        duration_score = self.duration_similarity(source_duration_ms, candidate_duration_ms)

        confidence = (title_score * 0.60) + (artist_score * 0.30) + (duration_score * 0.10)
        # two suffixed titles whose own names clearly differ stay under the 0.70
        # a library match needs, even when artist and duration agree fully
        if _bases_disagree:
            confidence = min(confidence, 0.55)

        # Apply duration penalty when there is a significant duration mismatch (>15s and >15%)
        if significant_duration_mismatch:
            duration_penalty = min(0.35, max(0.15, diff_ratio * 0.35))
            confidence = max(0.0, confidence - duration_penalty)

        return confidence, "standard_match"

    def calculate_match_confidence(self, spotify_track: SpotifyTrack, plex_track: TrackInfo) -> Tuple[float, str]:
        """Calculates a confidence score using a prioritized model, starting with a strict 'core' title check."""
        return self.score_track_match(
            source_title=spotify_track.name,
            source_artists=spotify_track.artists,
            source_duration_ms=spotify_track.duration_ms,
            candidate_title=plex_track.title,
            candidate_artists=[plex_track.artist] if plex_track.artist else [],
            candidate_duration_ms=plex_track.duration if plex_track.duration else 0
        )
    
    def find_best_match(self, spotify_track: SpotifyTrack, plex_tracks: List[TrackInfo]) -> MatchResult:
        """Finds the best Plex track match from a list of candidates."""
        best_match = None
        best_confidence = 0.0
        best_match_type = "no_match"
        
        if not plex_tracks:
            return MatchResult(spotify_track, None, 0.0, "no_candidates")

        for plex_track in plex_tracks:
            confidence, match_type = self.calculate_match_confidence(spotify_track, plex_track)
            
            if confidence > best_confidence:
                best_confidence = confidence
                best_match = plex_track
                best_match_type = match_type
        
        return MatchResult(
            spotify_track=spotify_track,
            plex_track=best_match,
            confidence=best_confidence,
            match_type=best_match_type
        )
    
    def detect_album_in_title(self, track_title: str, album_name: str = None) -> Tuple[str, bool]:
        """
        Detect if album name appears in track title and return cleaned version.
        Returns (cleaned_title, album_detected) tuple.
        """
        if not track_title:
            return "", False
            
        original_title = track_title
        title_lower = track_title.lower()
        
        # Common patterns where album name appears in track titles
        album_patterns = [
            r'\s*-\s*(.+)$',      # "Track - Album" (most common)
            r'\s*\|\s*(.+)$',     # "Track | Album" 
            r'\s*\(\s*(.+)\s*\)$' # "Track (Album)" 
        ]
        
        # If we have album name, check if it appears in the title
        if album_name:
            album_clean = album_name.lower().strip()
            
            for pattern in album_patterns:
                match = re.search(pattern, track_title)
                if match:
                    potential_album = match.group(1).lower().strip()
                    
                    # Check if the extracted part matches the album name with better fuzzy matching
                    similarity_threshold = 0.8
                    
                    # Calculate similarity between potential album and actual album
                    if potential_album == album_clean:
                        similarity = 1.0  # Exact match
                    elif potential_album in album_clean or album_clean in potential_album:
                        # Substring match - calculate how much overlap
                        shorter = min(len(potential_album), len(album_clean))
                        longer = max(len(potential_album), len(album_clean))
                        similarity = shorter / longer if longer > 0 else 0.0
                    else:
                        # Use string similarity for fuzzy matching
                        similarity = self.similarity_score(potential_album, album_clean)
                    
                    if similarity >= similarity_threshold:
                        # Remove the album part from the title
                        cleaned_title = re.sub(pattern, '', track_title).strip()
                        
                        # SAFETY CHECK: Don't return empty or too-short titles
                        if not cleaned_title or len(cleaned_title.strip()) < 2:
                            logger.warning(f"Album removal would create empty title: '{original_title}' → '{cleaned_title}' - keeping original")
                            return track_title, False
                        
                        # SAFETY CHECK: Don't remove if it would leave only articles or very short words
                        words = cleaned_title.split()
                        meaningful_words = [w for w in words if len(w) > 2 and w.lower() not in ['the', 'and', 'or', 'of', 'a', 'an']]
                        if not meaningful_words:
                            logger.warning(f"Album removal would leave only short words: '{original_title}' → '{cleaned_title}' - keeping original")
                            return track_title, False
                        
                        logger.debug(f"Detected album in title: '{original_title}' → '{cleaned_title}' (removed: '{match.group(1)}', similarity: {similarity:.2f})")
                        return cleaned_title, True
        
        # Fallback: detect common album-like suffixes even without album context
        # Look for patterns that might be album names (usually after dash)
        dash_pattern = r'\s*-\s*([A-Za-z][A-Za-z0-9\s&\-\']{3,30})$'
        match = re.search(dash_pattern, track_title)
        if match:
            potential_album_part = match.group(1).strip()
            
            # Heuristics: likely an album name if it:
            # - Doesn't contain common track descriptors
            # - Is reasonable length (4-30 chars)
            # - Doesn't look like a feature/remix indicator
            exclude_patterns = [
                r'\b(remix|mix|edit|version|live|acoustic|instrumental|demo|feat|ft|featuring)\b',
                # Edition/master decoration ("Song - Deluxe", "Song - Mono")
                # is not an album name either — without this, this heuristic
                # strips it here before generate_download_queries' Priority 5
                # last-resort ever gets a chance to, so the faithful
                # "artist song deluxe" query is never tried at all.
                r'\b(' + '|'.join(re.escape(tok) for tok in self._VERSION_TOKENS) + r')\b',
            ]
            
            is_likely_album = True
            for exclude_pattern in exclude_patterns:
                if re.search(exclude_pattern, potential_album_part.lower()):
                    is_likely_album = False
                    break
            
            if is_likely_album and 4 <= len(potential_album_part) <= 30:
                cleaned_title = re.sub(dash_pattern, '', track_title).strip()
                logger.debug(f"Heuristic album detection: '{original_title}' → '{cleaned_title}' (removed: '{potential_album_part}')")
                return cleaned_title, True
        
        return track_title, False

    # A title-only query (no artist) is a BROADCAST to the whole Soulseek
    # network, and every peer holding a match opens a connection back. "alex"
    # or "SISTERS" matches on thousands of peers at once, which exhausts the
    # NAT connection-tracking table on a consumer router and takes the user's
    # entire internet connection down — not just SoulSync's (#1102, and the
    # same root cause as slskd#1598).
    #
    # A short title is also where the query is worth least: it returns noise
    # the matcher discards anyway, so we pay the whole connection cost for
    # almost no match value. A distinctive title ("Californication",
    # "Bohemian Rhapsody") still earns its broadcast, which is what the
    # title-only fallback was added for.
    # Length, not word count. Word count looks like a distinctiveness signal
    # and isn't: "Kid A" is two words and five characters, and matches about as
    # much of the network as "alex" does. Total length is what predicts how
    # many peers answer.
    _TITLE_ONLY_MIN_CHARS = 12

    @classmethod
    def _title_is_distinctive_enough_to_broadcast(cls, title: str) -> bool:
        """May ``title`` be searched on its own, without an artist to narrow it?"""
        cleaned = " ".join(str(title or "").split())
        return len(cleaned) >= cls._TITLE_ONLY_MIN_CHARS

    # EDITION decoration only: markers that distinguish two masters/releases of
    # THE SAME RECORDING. Stripping these can only change which pressing you get.
    #
    # Performance markers — live, remix, acoustic, instrumental, radio/club/
    # extended edits, demos, slowed/sped-up edits — are deliberately NOT here.
    # They name a different take, and the version gate in
    # calculate_slskd_match_confidence only rejects on the CANDIDATE's version:
    # a plain studio file classifies as 'original' and is never rejected, so a
    # query stripped down to "Song" would happily return the studio cut for a
    # source that asked for "Song (Live)" — silently substituting a different
    # performance. An edition strip has no such failure mode.
    _VERSION_TOKENS = (
        'remaster', 'remastered', 'mono', 'stereo', 'anniversary',
        'deluxe', 'expanded', 'reissue', 'tv size', 'tv-size', 'edition',
    )
    # Performance markers that keep a decoration from being edition-only even
    # when an edition token also appears in it — "(Live at the Deluxe
    # Anniversary Tour)" contains "deluxe" and "anniversary", but it also
    # names a different TAKE, and stripping the whole bracket would lose that
    # along with the edition note. See the safety note below _VERSION_TOKENS'
    # own docstring: this is the same failure mode, reached through a mixed
    # label instead of a bare performance one.
    _PERFORMANCE_TOKENS = (
        'live', 'remix', 'mix', 'edit', 'acoustic', 'instrumental', 'radio',
        'extended', 'club', 'demo', 'slowed', 'sped up', 'spedup', 'mashup',
        'bootleg', 'version', 'ver',
    )
    # Connector words/numbers allowed alongside an edition token without
    # disqualifying the decoration — "30th Anniversary Remaster" is still
    # edition-only even though "30th" isn't itself a token.
    _EDITION_STOPWORDS = frozenset({'the', 'a', 'an', 'of', 'and'})
    _EDITION_NUMBER = re.compile(r"\d{1,4}(st|nd|rd|th)?")
    _BRACKETED_GROUP = re.compile(r'\s*[\(\[]([^)\]]*)[)\]]')
    _DASH_CHAR = re.compile(r'[-–—]')

    def _is_edition_only_text(self, text: str) -> bool:
        """Is `text` composed ENTIRELY of edition decoration (tokens, numbers/
        ordinals, light connector words) with no performance marker and no
        unrelated content? Used to decide whether a bracket/dash-tail is safe
        to drop outright."""
        low = text.lower()
        if not any(tok in low for tok in self._VERSION_TOKENS):
            return False
        if any(re.search(r'\b' + re.escape(tok) + r'\b', low)
               for tok in self._PERFORMANCE_TOKENS):
            return False
        # Whole-content check: every remaining word must be a number/ordinal,
        # a stopword, or part of a recognized edition token — otherwise the
        # text carries unrelated content ("Stereo Hearts" is a real title,
        # not a mono/stereo mix note) and stripping it would drop more than
        # the edition note.
        residual = low
        # Longest first: 'remaster' is a prefix of 'remastered', so removing
        # it first would leave a stray "ed" that isn't a stopword/number and
        # wrongly fail this check.
        for tok in sorted(self._VERSION_TOKENS, key=len, reverse=True):
            residual = residual.replace(tok, ' ')
        for word in re.findall(r"[a-z0-9']+", residual):
            if word in self._EDITION_STOPWORDS:
                continue
            if self._EDITION_NUMBER.fullmatch(word):
                continue
            return False
        return True

    def _dash_tail_edition_split(self, title: str) -> Optional[str]:
        """`title` with a trailing "-<edition>" segment removed, or None if
        none qualifies.

        Tries every -/–/— position, RIGHT TO LEFT, and takes the first whose
        trailing segment is edition-only. Whitespace around the separator is
        optional (`"Nevermind–30th Anniversary Remaster"` must strip same as
        the spaced form), which makes a naive "split on any dash" ambiguous
        for a tail with its own internal hyphen — "the WORLD - TV-Size" has a
        candidate split inside "TV-Size" itself. Right-to-left resolves it for
        free: that inner candidate's tail is just "Size", which isn't
        edition-only, so it's rejected and the search continues left to the
        real separator, whose tail "TV-Size" IS a recognized token.
        """
        positions = [m.start() for m in self._DASH_CHAR.finditer(title)]
        for pos in reversed(positions):
            prefix = title[:pos].rstrip(' -–—')
            tail = title[pos + 1:].strip()
            if not prefix or not tail:
                continue
            if self._is_edition_only_text(tail):
                return prefix
        return None

    def _strip_version_decoration(self, title: str) -> str:
        """`title` with version-bearing decoration removed.

        Drops bracketed groups and a trailing "-<edition>" segment ONLY when
        their COMPLETE content is edition-only, so "Africa" is untouched, "Old
        Town Road (feat. Billy Ray Cyrus)" keeps its credit (no edition
        token), "Sweet Dreams (Are Made of This) [2005 Remaster]" loses just
        the remaster note, and "(Live at the Deluxe Anniversary Tour)" is left
        alone entirely — an edition token sharing a bracket with a performance
        marker does not make it safe to drop the performance marker too.
        Returns '' if stripping would leave nothing.
        """
        if not title:
            return ''

        stripped = self._BRACKETED_GROUP.sub(
            lambda m: '' if self._is_edition_only_text(m.group(1)) else m.group(0), title)

        dash_stripped = self._dash_tail_edition_split(stripped)
        if dash_stripped is not None:
            stripped = dash_stripped

        return ' '.join(stripped.split()).strip(' -–—')

    _APOSTROPHES = re.compile(r"[\u2019\u2018'`\u00b4]")

    def _with_apostrophes_as_spaces(self, track):
        """a copy of the track for building search text: its title, artists
        and album with each apostrophe turned into a space. the track itself
        is untouched (scoring still sees the real names)."""
        import copy
        fix = lambda v: self._APOSTROPHES.sub(' ', v) if isinstance(v, str) else v  # noqa: E731
        try:
            clone = copy.copy(track)
            for attr in ('name', 'album', 'album_name', 'album_title'):
                if isinstance(getattr(clone, attr, None), str):
                    object.__setattr__(clone, attr, fix(getattr(clone, attr)))
            artists = getattr(clone, 'artists', None)
            if isinstance(artists, (list, tuple)):
                object.__setattr__(clone, 'artists', type(artists)(fix(a) for a in artists))
            return clone
        except Exception:  # noqa: BLE001 - a track that can't be copied is searched as it is
            return track

    def generate_download_queries(self, spotify_track: SpotifyTrack) -> List[str]:
        """
        Generate multiple search query variations for better matching.
        Returns queries in order of preference (cleaned titles first, then original).
        """
        return self._search_writer(spotify_track)._build_download_queries(spotify_track)

    _GUEST_CREDIT = re.compile(
        r'\s*[\(\[]\s*(?:feat|ft|featuring)\b[^\)\]]*[\)\]]|\s+(?:feat|ft)\.\s.*$', re.IGNORECASE)

    def _build_download_queries(self, spotify_track: SpotifyTrack) -> List[str]:
        # an apostrophe is sent as a space. every query here is built from
        # normalised text, and normalising DELETES apostrophes: "Don't Stop
        # Believin'" was searched as "dont stop believin". measured against
        # slskd (Nov 25 2026, "journey ..."): "dont" 0 files, "don't" 610,
        # "don t" 1,104. soulseek matches whole words and peers' file names
        # keep the apostrophe, which splits the word, so "dont" is a word
        # almost no file has. every title with a contraction or a possessive
        # had been coming back empty from all but the last-resort queries.
        spotify_track = self._with_apostrophes_as_spaces(spotify_track)

        queries = []

        if not spotify_track.artists:
            # No artist info - just use track name variations
            queries.append(self.clean_title(spotify_track.name))
            # Deliberately NOT extended with a Priority 5 stripped-title query:
            # calculate_slskd_match_confidence's minimum artist gate rejects
            # any non-YouTube candidate with artist_score < 0.25, and with no
            # source artist at all the loop that computes artist_score never
            # runs, so it is unconditionally 0.0 — every candidate a search
            # here could return is mathematically rejected before scoring
            # finishes. Firing an extra broadcast-guarded query for a result
            # that can never be accepted is pure network cost for zero
            # possible benefit — worse than doing nothing.
            return queries

        # If artist or title contains non-ASCII (e.g. Japanese, Chinese, Korean),
        # add a raw query first — Soulseek filenames often use original characters,
        # and unidecode mangles CJK text into wrong romanizations (Chinese pinyin for Japanese kanji).
        raw_artist = spotify_track.artists[0].strip()
        raw_title = spotify_track.name.strip()
        # #2248 / #2352: Stylized titles with spaces between single characters
        # (e.g. "モ　ミ　ア　ゲ..."). When collapsed, drop the spaced query variant
        # that slskd refuses and search with the collapsed title instead.
        collapsed = _collapse_spaced_characters(raw_title)
        effective_raw_title = collapsed or raw_title
        if raw_artist and effective_raw_title and not (raw_artist + effective_raw_title).isascii():
            raw_query = f"{raw_artist} {effective_raw_title}".strip()
            queries.append(raw_query)
            logger.debug(f"NON-ASCII: Raw original query: '{raw_query}'")

            # #2248: Shortened query in the original script (e.g. Cyrillic title before " - " / "(...)")
            raw_short = _raw_short_title(effective_raw_title)
            if raw_short and raw_short != effective_raw_title:
                queries.append(f"{raw_artist} {raw_short}".strip())
                if len(raw_short) >= 4:
                    queries.append(raw_short)

            # #2249: Traditional -> Simplified Chinese query variant
            own_title = raw_short or effective_raw_title
            simp_artist = _fold_traditional_chinese(raw_artist)
            simp_title = _fold_traditional_chinese(own_title)
            if simp_title != own_title or simp_artist != raw_artist:
                if self._fold_chinese:
                    queries.append(f"{simp_artist} {simp_title}".strip())
                else:
                    # kana in the song: it is Japanese, no file has its names
                    # in their Chinese form. the title by itself still goes
                    # out, as it is written: it was the only query that found
                    # 日本総大将, peers leave the singers out (#2971)
                    simp_title = own_title
                if len(simp_title) >= 2:
                    queries.append(simp_title)

        if collapsed:
            if raw_artist and f"{raw_artist} {collapsed}".strip() not in queries:
                queries.append(f"{raw_artist} {collapsed}".strip())
            if collapsed not in queries:
                queries.append(collapsed)

        artist = self.clean_artist(spotify_track.artists[0])
        original_title = collapsed or spotify_track.name

        # Get album name if available - try multiple attribute names
        album_name = None
        for attr in ['album', 'album_name', 'album_title']:
            album_name = getattr(spotify_track, attr, None)
            if album_name:
                break

        # 'Unknown Album' is the no-album placeholder stored on album-less
        # playlist entries — as a search term it poisons the priority query
        # (no peer has such an album; the search returns nothing).
        if album_name and is_placeholder_album(album_name):
            album_name = None

        # PRIORITY 0: Try exact Artist + Album + Title
        # For Soulseek this matches the typical folder structure (Artist/Album/Track)
        # and prevents wrong-artist downloads when the artist name appears as an album
        # name in another artist's library. For other sources it narrows text search.
        if album_name and album_name.lower() not in ['single', 'ep', 'greatest hits']:
             # a spaced album ("モ　ミ　ア　ゲ") is one search word per
             # character: collapse it like the title (#2352, #2758)
             album_text = _collapse_spaced_characters(album_name) or album_name
             # a single named after its song carries the guest too, and
             # "feat." was sent as the word "featured" (#2958)
             album_clean = self.clean_album_name(self._GUEST_CREDIT.sub('', album_text).strip() or album_text)
             if album_clean:
                 # Standard query: Artist Album Title
                 queries.append(f"{artist} {album_clean} {self.clean_title(original_title)}".strip())
                 logger.debug(f"PRIORITY 0: Artist + Album + Title query: '{artist} {album_clean} {self.clean_title(original_title)}'")

        # PRIORITY 1: Try removing potential album from title FIRST
        cleaned_title, album_detected = self.detect_album_in_title(original_title, album_name)
        if album_detected and cleaned_title != original_title:
            cleaned_track = self.clean_title(cleaned_title)
            if cleaned_track:
                queries.append(f"{artist} {cleaned_track}".strip())
                logger.debug(f"PRIORITY 1: Album-cleaned query: '{artist} {cleaned_track}'")
        
        # PRIORITY 2: Try simplified versions, but preserve important version info
        # Only remove content that's likely to be album names or noise, not version info
        
        # Pattern 1: Intelligently handle content after " - "
        # Only remove if it looks like album names, preserve version info like "slowed", "remix", etc.
        dash_pattern = r'^([^-]+?)\s*-\s*(.+)$'
        match = re.search(dash_pattern, original_title.strip())
        if match:
            title_part = match.group(1).strip()
            dash_content = match.group(2).strip().lower()
            
            # Define version keywords that should be preserved
            preserve_keywords = [
                'slowed', 'reverb', 'sped up', 'speed up', 'spedup', 'slowdown',
                'remix', 'mix', 'edit', 'version', 'remaster', 'acoustic',
                'live', 'demo', 'instrumental', 'radio', 'extended', 'club',
                'original', 'clean', 'explicit', 'mashup', 'bootleg'
            ] + list(self._VERSION_TOKENS)
            
            # Check if the dash content contains version keywords
            should_preserve = any(keyword in dash_content for keyword in preserve_keywords)
            
            if not should_preserve and title_part and len(title_part) >= 3:
                # This looks like album content, safe to remove
                dash_clean = self.clean_title(title_part)
                if dash_clean and dash_clean not in [self.clean_title(q.split(' ', 1)[1]) for q in queries if ' ' in q]:
                    queries.append(f"{artist} {dash_clean}".strip())
                    logger.debug(f"PRIORITY 2: Dash-cleaned query (removed album): '{artist} {dash_clean}'")
            elif should_preserve:
                logger.debug(f"PRESERVED: Keeping dash content '{dash_content}' as it appears to be version info")
        
        # Pattern 2: Only remove parentheses that contain noise (feat, explicit, etc), not version info
        # Check if parentheses contain version-related keywords before removing
        paren_pattern = r'^(.+?)\s*\(([^)]+)\)(.*)$'
        paren_match = re.search(paren_pattern, original_title)
        if paren_match:
            before_paren = paren_match.group(1).strip()
            paren_content = paren_match.group(2).strip().lower()
            after_paren = paren_match.group(3).strip()
            
            # Define what we consider "noise" vs "important version info"
            noise_keywords = ['feat', 'ft', 'featuring', 'explicit', 'clean']
            # Expanded version keywords to match the dash preserve keywords
            version_keywords = [
                'slowed', 'reverb', 'sped up', 'speed up', 'spedup', 'slowdown',
                'remix', 'mix', 'edit', 'version', 'remaster', 'acoustic', 
                'live', 'demo', 'instrumental', 'radio', 'extended', 'club',
                'original', 'mashup', 'bootleg'
            ]
            
            # Only remove parentheses if they contain noise, not version info
            is_noise = any(keyword in paren_content for keyword in noise_keywords)
            is_version = any(keyword in paren_content for keyword in version_keywords)
            
            if is_noise and not is_version and before_paren:
                simple_title = (before_paren + ' ' + after_paren).strip()
                if simple_title and len(simple_title) >= 3:
                    simple_clean = self.clean_title(simple_title)
                    if simple_clean and simple_clean not in [self.clean_title(q.split(' ', 1)[1]) for q in queries if ' ' in q]:
                        queries.append(f"{artist} {simple_clean}".strip())
                        logger.debug(f"PRIORITY 2: Noise-removed query: '{artist} {simple_clean}'")
            elif is_version:
                logger.debug(f"PRESERVED: Keeping parentheses content '({paren_content})' as it appears to be version info")
        
        # PRIORITY 3: Original query (ONLY if no album was detected or if it's different)
        original_track_clean = self.clean_title(original_title)
        if not album_detected or not queries:  # Only add original if no album detected or no other queries
            if original_track_clean not in [q.split(' ', 1)[1] for q in queries if ' ' in q]:
                queries.append(f"{artist} {original_track_clean}".strip())
                logger.debug(f"PRIORITY 3: Original query: '{artist} {original_track_clean}'")

        # "\u00dcber den Wolken" is filed as "Ueber den Wolken" as often, and the
        # queries above only say "uber"
        as_written = (spotify_track.artists[0], original_title)
        spelled_out = tuple(spell_out_umlauts(text) for text in as_written)
        if spelled_out != as_written:
            queries.append(f"{self.clean_artist(spelled_out[0])} {self.clean_title(spelled_out[1])}".strip())

        # PRIORITY 4: Clean title without artist (broadens results when artist name limits matches)
        if original_track_clean and original_track_clean not in [q.lower() for q in queries]:
            if self._title_is_distinctive_enough_to_broadcast(original_track_clean):
                queries.append(original_track_clean)
                logger.debug(f"PRIORITY 4: Title-only query: '{original_track_clean}'")
            else:
                # Every artist-qualified query above still runs; only the
                # unqualified broadcast is withheld (#1102).
                logger.debug(
                    f"PRIORITY 4: skipping title-only query for short title "
                    f"'{original_track_clean}' — too broad to search without an artist")

        # PRIORITY 5: LAST RESORT — drop EDITION decoration ("[2005 Remaster]",
        # "(Deluxe)", "(Mono)").
        #
        # Priorities 1-2 deliberately PRESERVE version info so a search for a
        # specific cut doesn't return a different one. That is right, but it is
        # also absolute: every rung of the ladder above carries the suffix, so
        # when no peer happens to share that exact pressing the track never
        # resolves at all. On a live library that is what a wishlist entry stuck
        # at retry 6 looks like — "Sweet Dreams (Are Made of This) [2005
        # Remaster]", "KAZENO LONELY WAY (2022 Remaster)" — tracks that are
        # trivially available in some other edition of the same recording.
        #
        # Two things keep this safe. _VERSION_TOKENS covers editions only, never
        # a different take (see its comment). And ordering: this query runs only
        # after every version-faithful one has come up empty, so a wrong-edition
        # result can never displace a right-edition one.
        version_stripped = self._strip_version_decoration(original_title)
        if version_stripped and version_stripped.lower() != original_title.strip().lower():
            stripped_clean = self.clean_title(version_stripped)
            if stripped_clean:
                candidates = []
                # A punctuation-only source artist ("...", "- - -") cleans to
                # '', and f"{artist} {x}".strip() would then silently BECOME
                # the unqualified broadcast form — skipping the distinctiveness
                # gate below entirely. Only add the artist-qualified candidate
                # when there is actually an artist to qualify it with.
                if artist:
                    candidates.append(f"{artist} {stripped_clean}".strip())
                # The unqualified variant is still a broadcast, and stripping
                # decoration only makes the title SHORTER — "Kid A (2009
                # Remaster)" strips to "kid a". So it has to clear the same
                # distinctiveness bar as PRIORITY 4 (#1102); the artist-qualified
                # query above is unaffected either way.
                if self._title_is_distinctive_enough_to_broadcast(stripped_clean):
                    candidates.append(stripped_clean)
                for candidate in candidates:
                    if candidate.lower() not in [q.lower() for q in queries]:
                        queries.append(candidate)
                        logger.debug(f"PRIORITY 5: Version-stripped last resort: '{candidate}'")

        # Remove duplicates while preserving order
        unique_queries = []
        seen = set()
        for query in queries:
            if query.lower() not in seen:
                unique_queries.append(query)
                seen.add(query.lower())
        
        return unique_queries

    def generate_download_query(self, spotify_track: SpotifyTrack) -> str:
        """
        Generate optimized search query for downloading tracks.
        Returns the most specific query (backward compatibility).
        """
        queries = self.generate_download_queries(spotify_track)
        return queries[0] if queries else ""
        
    
    @staticmethod
    def _candidate_text(slskd_track) -> str:
        """The text the matcher reads off a result.

        Soulseek: the path. YouTube: just the title after the video id, since
        'videoId||title' is not a path and the id only drags the score down.
        A catalog hit is 'videoId||Sugar', so the id was most of the string
        and exact matches fell under the threshold (#1817).
        """
        filename = slskd_track.filename or ''
        if getattr(slskd_track, 'username', None) == 'youtube' and '||' in filename:
            return filename.split('||', 1)[1]
        return filename

    # what people call the folder they share. "music" is near enough to "Muse"
    # that every file in one had half an artist match
    _SHARE_FOLDERS = frozenset({'music', 'musik', 'musica', 'musique', 'my music', 'audio', 'media', 'songs',
                                'mp3', 'flac', 'lossless', 'shared', 'share', 'downloads', 'complete'})
    _FOLDER_NOTES = re.compile(r'\[[^\]]*\]|\([^)]*\)|\{[^}]*\}|【[^】]*】')

    def _album_folder_named(self, album_name, filename) -> bool:
        """is the file inside a folder of this album? "[2025.02.25] Legend-
        Changer" and "Various Artists - [2025] [LZC-3029] - Legend-Changer" are
        both the folder of "Legend-Changer". The file's own name doesn't count:
        on a single it is the song's title."""
        wanted = self.clean_album_name(album_name or '')
        if not wanted:
            return False
        for folder in re.split(r'[/\\]', filename or '')[:-1]:
            bare = self._FOLDER_NOTES.sub(' ', folder)
            for part in (folder, bare, *re.split(r'\s+[-–—]\s+', bare)):
                part = self.normalize_string(re.sub(r'^\s*(?:19|20)\d{2}(?:[.\-]\d{2}){0,2}(?=\s|$)', '', part))
                if (part and not numbers_conflict(album_name, part)
                        and acceleration.ratio(wanted, part) >= 0.85):
                    return True
        return False

    def _artist_is_unreadable(self, track, album_name, filename) -> bool:
        """does a missing artist say nothing about this file? Only for artists
        all written in another script, and only in the album's own folder. When
        the folders are in that script too, an album named after the song isn't
        enough: a cover's single is called the same."""
        artists = [a for a in (track.artists or []) if a]
        if not artists or not all(has_strong_nonlatin(a) for a in artists):
            return False
        if not self._album_folder_named(album_name, filename):
            return False
        folders = ' '.join(re.split(r'[/\\]', filename or '')[:-1])
        for name in (album_name, track.name):
            folders = folders.replace(name or '', ' ')
        return (not has_strong_nonlatin(folders)
                or self.clean_album_name(album_name) != self.clean_title(track.name))

    # "Bon Iver - Blood Bank - 04 - Woods": the track number, with the title after it
    _NUMBER_THEN_TITLE = re.compile(r'\s+-\s+((?:\d{1,2}[-.])?\d{1,3})(?:\s+-\s+|\.\s+)(?=\S)')

    def _file_names_another_song(self, title: str, song: str, song_raw: str, elsewhere: bool) -> bool:
        """the file's own name is clearly another title (``title`` and ``song``
        normalized, ``song_raw`` as written).

        with the right artist and album and an equal length any title passed.
        the lines come from 1,296 songs that were downloaded and kept: none
        of them is under 0.53. ``elsewhere``: the title does stand in the
        path, as the album or the artist, so nothing else speaks for the file.
        a name with no letters, a "Track 01", other scripts and a shorter
        spelling of the title prove nothing"""
        if not title or not re.search(r'[a-z]', song or '') or is_placeholder_title(song):
            return False
        if has_strong_nonlatin(title) or has_strong_nonlatin(song):
            return False
        if re.search(r'\b' + re.escape(song) + r'\b', title):
            return False
        # "Some Artist - Titel": each piece speaks for itself
        pieces = {song, *(self.normalize_string(p) for p in re.split(r'\s+-\s+', song_raw or ''))}
        likeness = max(acceleration.ratio(*pair)
                       for piece in pieces if piece for pair in ((title, piece), (piece, title)))
        return likeness < 0.6 if elsewhere else likeness <= 0.5

    @classmethod
    def _candidate_song_text(cls, candidate_text: str, wanted: str = '') -> str:
        """the song part of a result: no folders, extension, track number or
        streaming id. those carry numbers of their own that say nothing about
        which song it is. what stands before a track number is the artist and
        the album, not the song (#3038). ``wanted``: a title that is itself
        that number ("22") is no track number."""
        text = candidate_text or ''
        if '||' in text:
            return text.split('||', 1)[1]
        text = re.split(r'[\\/]', text)[-1]
        text = re.sub(r'\.[A-Za-z0-9]{2,5}$', '', text)
        numbers = [m for m in cls._NUMBER_THEN_TITLE.finditer(text)
                   if m.group(1) != (wanted or '').strip()]
        if numbers:
            return text[numbers[-1].end():]
        return strip_track_prefix(text)

    def calculate_slskd_match_confidence(self, spotify_track: SpotifyTrack, slskd_track: TrackResult) -> float:
        """
        Calculates a confidence score for a Soulseek track against a Spotify track.
        Uses full-string similarity matching (like Soularr) instead of substring matching
        to prevent false positives like "Girls" matching "Girls Girls Girls".
        """
        if getattr(slskd_track, 'artist_unreadable', False):
            slskd_track.artist_unreadable = False   # said again below, for this artist
        # Normalize the Spotify track info once for efficiency
        spotify_title_norm = self.normalize_string(spotify_track.name)
        spotify_artists_norm = self.normalize_many(spotify_track.artists)

        # --- Source Type ---
        is_youtube = slskd_track.username == 'youtube'

        # The slskd filename is our primary source of truth, so normalize it
        candidate_text = self._candidate_text(slskd_track)
        slskd_filename_norm = self.normalize_string(candidate_text)

        # numbers say which one it is: 'Messages Pt. 1 [ABGT696]' is not
        # 'Messages Pt. 4 [ABGT696]', and neither is ABGT699's. char similarity
        # scored them 0.97, so two slots of one episode got the same file (#2134)
        if numbers_conflict(spotify_track.name or '',
                            self._candidate_song_text(candidate_text, spotify_track.name)):
            logger.debug(f"Number reject: '{spotify_track.name}' vs '{slskd_track.filename[:80]}'")
            return 0.0

        # 1. Title Score: Use full-string similarity instead of substring matching
        # This prevents false positives like "Love" matching "Loveless"
        # #2352: Collapse stylized single-character-spaced titles on both sides
        # (e.g. 'モ　ミ　ア　ゲ...' -> 'モミアゲ...') so they match unspaced filenames.
        _collapsed_spotify = _collapse_spaced_characters(spotify_track.name or '')
        spotify_cleaned_title = self.clean_title(_collapsed_spotify or spotify_track.name)

        # Calculate full-string similarity ratio (0.0 to 1.0) like Soularr does
        title_ratio = acceleration.ratio(spotify_cleaned_title, slskd_filename_norm)

        # Boost score if title appears as a complete word in the file's own
        # name. it was looked for in the whole path, album folder included, so
        # on a self-titled album every track got it: asked for "Paranoid",
        # ".../Paranoid/02 - Planet Caravan.flac" scored 0.67 and "Iron Man"
        # 0.69, both over the bar, and the wrong song was downloaded.
        _candidate_song_raw = self._candidate_song_text(candidate_text, spotify_track.name)
        _collapsed_cand = _collapse_spaced_characters(_candidate_song_raw)
        _song_norm = self.normalize_string(_collapsed_cand or _candidate_song_raw)
        if _collapsed_cand:
            title_ratio = max(title_ratio, acceleration.ratio(spotify_cleaned_title, _song_norm))
        # the file's name as the WHOLE path's normalising left it, too: a
        # path with CJK in it keeps other scripts as they are, where the file
        # name normalised on its own would transliterate them (#2246)
        _folders_norm = self.normalize_string(
            ' '.join(re.split(r'[/\\]', candidate_text)[:-1])) if not is_youtube else ''
        _file_in_path_norm = (slskd_filename_norm[len(_folders_norm):]
                              if _folders_norm and slskd_filename_norm.startswith(_folders_norm)
                              else '')
        # (what stands before the track number is no more the song there)
        if _song_norm and _song_norm in _file_in_path_norm:
            _file_in_path_norm = _file_in_path_norm[_file_in_path_norm.rfind(_song_norm):]
        _title_word = r'\b' + re.escape(spotify_cleaned_title) + r'\b'
        has_word_boundary = bool(spotify_cleaned_title) and bool(
            re.search(_title_word, _song_norm) or re.search(_title_word, _file_in_path_norm))
        # the title stands in the path, but only as the album or the artist:
        # the likeness of the whole path is that name's, not the song's.
        # "Blood Bank/04 - Woods.flac" got 0.89 for "Blood Bank" (#3038)
        if not is_youtube and not has_word_boundary and '||' not in candidate_text:
            _elsewhere = bool(spotify_cleaned_title) and bool(
                re.search(_title_word, slskd_filename_norm))
            if self._file_names_another_song(
                    spotify_cleaned_title, _song_norm, _candidate_song_raw, _elsewhere):
                logger.debug(f"Other song reject: '{spotify_track.name}' vs '{slskd_track.filename[:80]}'")
                return 0.0

        if has_word_boundary:
            # Title exists as complete word - significant bonus
            title_score = min(1.0, title_ratio + 0.3)
        else:
            # No word boundary match - rely on similarity ratio only
            title_score = title_ratio

        # 2. Artist Score: Word-boundary matching for artists to prevent false positives
        # like "muse" matching "museum" or "art" matching "heart".
        # Falls back to similarity matching for misspellings/variations.
        best_artist_similarity = 0.0

        # Split original filename into segments for per-segment matching.
        # Handles path separators (/, \) and YouTube's || delimiter.
        _artist_segments = re.split(r'[/\\|]+', candidate_text)
        # YouTube hands us the artist already. A catalog hit's title never
        # carries it, so without this the artist was nowhere to be found.
        if is_youtube and getattr(slskd_track, 'artist', None):
            _artist_segments.append(slskd_track.artist)
        _artist_segments_norm = self.normalize_many([s for s in _artist_segments if s.strip()])
        # #2392: a folder filed under the kana spelling ('ぬぬぬぬ') never matches the
        # romanized metadata artist ('nunununu'). Add a romanized copy of each kana-only
        # segment, and do the same for a kana-only metadata artist. Anything with kanji
        # is skipped so it can't turn into pinyin.
        _artist_segments_norm += [
            r for r in (_romanize_kana_only(s) for s in _artist_segments if s.strip()) if r
        ]
        spotify_artists_norm = spotify_artists_norm + [
            r for r in (_romanize_kana_only(a) for a in spotify_track.artists) if r
        ]

        # an artist that is only symbols ("!!!") normalises to nothing, so it is
        # looked for in the segments as they are written
        artist_score = 1.0 if any(symbol_name_in(a, seg) for a in spotify_track.artists
                                  for seg in _artist_segments) else 0.0

        for artist in spotify_artists_norm:
            if not artist:
                continue
            # Word boundary match against each segment — "muse" matches "muse" but not "museum"
            found_boundary = False
            for seg_norm in _artist_segments_norm:
                if re.search(r'\b' + re.escape(artist) + r'\b', seg_norm):
                    found_boundary = True
                    break
            # Also check full normalized string (handles flat filenames without separators)
            if not found_boundary and re.search(r'\b' + re.escape(artist) + r'\b', slskd_filename_norm):
                found_boundary = True

            if found_boundary:
                artist_score = 1.0
                break
            else:
                # Try similarity matching per path segment for misspellings/variations.
                # Comparing against the full filename dilutes the score because the artist
                # name is a small fraction of "artist/album/track.flac".
                for seg_norm in _artist_segments_norm:
                    if not seg_norm or seg_norm in self._SHARE_FOLDERS:
                        continue
                    seg_ratio = acceleration.ratio(artist, seg_norm)
                    best_artist_similarity = max(best_artist_similarity, seg_ratio)

        # If no exact artist match, use best similarity with penalty
        if artist_score == 0.0 and best_artist_similarity > 0:
            artist_score = best_artist_similarity * 0.7  # Penalize similarity-only matches

        # 3. Duration Score: Increased weight for better accuracy
        duration_score = self.duration_similarity(spotify_track.duration_ms, slskd_track.duration if slskd_track.duration else 0)
        # a length that is far off is another recording, not a weak match.
        # duration was only a weight here (15%), so a ten-minute extended mix
        # of a four-minute song scored 0.66 and a half-length clip could pass
        # too. the streaming sources have had a hard limit all along. generous
        # on purpose: a peer's listed length and the catalogue's can honestly
        # differ by a fade or a gap.
        # (a file that SAYS it is an extended or long version is not judged
        # here: that is a version, weighed and preferred or not below)
        if not is_youtube and not re.search(
                r'\b(?:extended|full\s*version|long\s*version|12\s*(?:inch|"))\b', candidate_text.lower()) \
                and self.duration_is_another_recording(
                    spotify_track.duration_ms, slskd_track.duration):
            logger.debug(f"Duration reject: '{spotify_track.name}' wants "
                         f"{spotify_track.duration_ms}ms, '{slskd_track.filename[:60]}' is "
                         f"{slskd_track.duration}ms")
            return 0.0

        # 4. Quality Bonus: Reduced to prevent boosting bad matches
        quality_bonus = 0.0
        if slskd_track.quality:
            if slskd_track.quality.lower() == 'flac':
                quality_bonus = 0.03  # Reduced from 0.07
            elif slskd_track.quality.lower() == 'mp3' and (slskd_track.bitrate or 0) >= 320:
                quality_bonus = 0.02  # Reduced from 0.05

        # 4b. Album Bonus/Penalty: Prefer results from the correct album folder.
        # Uses full-string similarity to prevent "Paradise" matching "Club Paradise".
        # The old subset check said "paradise" ⊂ {"club", "paradise"} = True, which was wrong.
        album_bonus = 0.0
        album_name = getattr(spotify_track, 'album', None)
        if album_name and not is_youtube:
            album_cleaned = self.clean_album_name(album_name)
            if album_cleaned:
                best_album_sim = 0.0
                path_segments = re.split(r'[/\\]', slskd_track.filename)
                for segment in path_segments:
                    if not segment:
                        continue
                    seg_cleaned = self.normalize_string(segment)
                    if not seg_cleaned:
                        continue
                    # the 696 folder is not the 699 album, however alike (#2134)
                    if numbers_conflict(album_name, segment):
                        continue
                    sim = acceleration.ratio(album_cleaned, seg_cleaned)
                    best_album_sim = max(best_album_sim, sim)

                if best_album_sim >= 0.85:
                    album_bonus = 0.10  # Strong album match (e.g. "Paradise" vs "Paradise")
                elif best_album_sim >= 0.60:
                    album_bonus = 0.03  # Partial match — small bonus
                # No penalty for low similarity — the file might just not have album folders
                # streaming hits ('id||Artist - Title') have no album folder,
                # so the album has to come from the field. without it every
                # compilation copy of a song tied and the api's order picked
                # the release, cd-only best-of included (#1866).
                if '||' in slskd_track.filename:
                    album_bonus = max(album_bonus, self.album_field_match(
                        album_name, getattr(slskd_track, 'album', None)))

        # A name in Japanese, Chinese, Korean... says nothing about a folder
        # that spells it in Latin letters or files the song under its series
        # ("Uma Musume/Legend-Changer/1-01 Legend-Changer.flac"): 0.19 is no
        # score then, just two scripts compared. The album's own folder, the
        # song's title in the file name and its length stand in for it, worth
        # less than any copy that does name the artist. (#2958)
        artist_unknown = (
            not is_youtube and artist_score < 0.5 and has_word_boundary and duration_score == 1.0
            and self._artist_is_unreadable(spotify_track, album_name, slskd_track.filename))
        if artist_unknown:
            artist_score = 0.5
            # downloads/validation.py asks for the artist's name in the path too
            slskd_track.artist_unreadable = True

        # 5. Special handling for short titles (high false positive risk)
        # Titles like "Run", "Love", "Girls", "Stay" need stricter artist matching.
        # Length alone is the risk signal — a short SUBSTRING is more likely to
        # accidentally appear inside an unrelated title. The old `or` clause
        # additionally flagged every single-word title regardless of length,
        # so an 11-character word like "Dumbfounded" (common for self-titled
        # tracks — same name as the containing album/single) got the same 60%
        # penalty as "Run" whenever artist-path matching was only fuzzy, often
        # dropping it below the pass threshold while multi-word sibling tracks
        # in the same album passed under identical artist-match conditions.
        is_short_title = len(spotify_cleaned_title) <= 5

        # --- Junk Artist Gate ---
        # Reject results from generic/compilation folders where metadata is unreliable.
        # These folders almost never contain properly tagged files for the target artist.
        _JUNK_ARTISTS = {'various artists', 'va', 'unknown artist', 'unknown album',
                         'various artist'}
        if not is_youtube:
            # ...unless the file's own name carries the artist: a compilation
            # filed the way beets and most rippers file one ("Various Artists/
            # Now 80s/05 - a-ha - Take On Me.flac") names its artist exactly
            # where it can be trusted, and a song that only ever came out on a
            # soundtrack or a compilation could not be found at all.
            _artist_in_song = any(
                a and re.search(r'\b' + re.escape(a) + r'\b', _song_norm) for a in spotify_artists_norm)
            for seg_norm in _artist_segments_norm:
                if seg_norm in _JUNK_ARTISTS and not _artist_in_song and not artist_unknown:
                    logger.debug(
                        f"Junk artist reject: '{spotify_track.name}' — path segment "
                        f"'{seg_norm}' in '{slskd_track.filename[:80]}'"
                    )
                    return 0.0
            # a tribute or karaoke act is not the artist it is named after.
            # "Queen Tribute Band/Greatest Hits/01 - Bohemian Rhapsody.flac"
            # holds the word "queen", which was all the artist check asked
            # for: it scored 1.00.
            for artist in spotify_artists_norm:
                for seg_norm in _artist_segments_norm:
                    if self._segment_is_derivative_act(artist, seg_norm):
                        logger.debug(
                            f"Derivative artist reject: '{spotify_track.name}' — "
                            f"'{seg_norm}' is not {artist!r}")
                        return 0.0

        # --- Minimum Title Gate ---
        # Reject matches where the title has almost no resemblance to the target.
        # Without this, artist + album bonus alone can push completely wrong tracks
        # past the confidence threshold (e.g. "West End Girl" matching "Tennis"
        # just because they're by the same artist on the same album).
        if not is_youtube and title_score < 0.30 and not has_word_boundary:
            logger.debug(
                f"Title gate reject: '{spotify_track.name}' vs '{slskd_track.filename[:60]}' "
                f"(title_score={title_score:.2f} < 0.30)"
            )
            return 0.0

        # --- Minimum Artist Gate ---
        # Reject matches where the artist has no resemblance to the target.
        # Without this, a perfect title match + good duration can push a completely
        # wrong artist past the confidence threshold (e.g. "Hexagons" by lizzylou06
        # when searching for "Hexagons" by Muse, or "Subhuman Nature" by Belvedere
        # when searching for "Subhuman" by Periphery).
        if not is_youtube and artist_score < 0.25:
            logger.debug(
                f"Artist gate reject: '{spotify_track.name}' by {spotify_track.artists} "
                f"vs '{slskd_track.filename[:60]}' (artist_score={artist_score:.2f} < 0.25)"
            )
            return 0.0

        # Softer artist gate for YouTube — artist extraction from video titles is
        # unreliable, but completely wrong uploaders should still be caught.
        if is_youtube and artist_score < 0.15:
            logger.debug(
                f"YouTube artist gate reject: '{spotify_track.name}' by {spotify_track.artists} "
                f"vs '{slskd_track.filename[:60]}' (artist_score={artist_score:.2f} < 0.15)"
            )
            return 0.0

        # --- Final Weighted Score ---

        if is_youtube:
            # For YouTube, artist gets more weight than before to reduce wrong-uploader matches.
            # Previous: Title 70%, Artist 10%, Duration 20% — artist was nearly irrelevant.
            # New: Title 60%, Artist 20%, Duration 20%
            final_confidence = (title_score * 0.60) + (artist_score * 0.20) + (duration_score * 0.20)
        else:
            # Standard weights for Soulseek (Artist is critical for correctness)
            # Rebalanced weights: Artist matching is now more important to prevent false positives
            final_confidence = (title_score * 0.45) + (artist_score * 0.40) + (duration_score * 0.15)

        # Apply short title penalty AFTER calculating base confidence
        # This allows perfect matches to still pass, but penalizes weak artist matches
        # For YouTube, skip penalty since artist matching is less reliable (searches are track-name-only)
        if is_short_title and artist_score < 0.5 and not is_youtube:
            # Heavy penalty but not complete rejection
            # Multiply by 0.4 (60% penalty) - still possible to pass if title+duration are perfect
            logger.debug(f"Short title '{spotify_cleaned_title}' with low artist match ({artist_score:.2f}) - applying 60% penalty")
            final_confidence *= 0.4

        # Add the quality and album bonuses to the final score
        final_confidence += quality_bonus + album_bonus

        # Store individual scores for debugging (used in enhanced version)
        slskd_track.title_score = title_score
        slskd_track.artist_score = artist_score
        slskd_track.duration_score = duration_score
        # kept apart because confidence caps at 1.0: two perfect matches of the
        # same song tie there, and this is what says which one is the album's
        # own release (#1866).
        slskd_track.album_match = album_bonus

        # Debug logging to track matching decisions
        if final_confidence > 0.3:  # Only log potential matches
            album_tag = f", Album: +{album_bonus:.2f}" if album_bonus > 0 else ""
            logger.debug(
                f"Match scoring ({'YT' if is_youtube else 'SLSK'}): '{spotify_track.name}' by {spotify_track.artists[0] if spotify_track.artists else 'Unknown'} "
                f"vs '{slskd_track.filename[:60]}...' | "
                f"Title: {title_score:.2f} (ratio: {title_ratio:.2f}, boundary: {has_word_boundary}), "
                f"Artist: {artist_score:.2f}, Duration: {duration_score:.2f}{album_tag}, "
                f"Final: {final_confidence:.2f} {'PASS' if final_confidence > 0.63 else 'FAIL'}"
            )
        
        # Ensure the final score doesn't exceed 1.0
        return min(final_confidence, 1.0)


    def find_best_slskd_matches(self, spotify_track: SpotifyTrack, slskd_results: List[TrackResult]) -> List[TrackResult]:
        """
        Scores and sorts a list of Soulseek results against a Spotify track.
        Returns the list of candidates sorted from best to worst match.
        """
        if not slskd_results:
            return []

        scored_results = []
        for slskd_track in slskd_results:
            confidence = self.calculate_slskd_match_confidence(spotify_track, slskd_track)
            # We temporarily store the confidence score on the object itself for sorting
            slskd_track.confidence = confidence 
            scored_results.append(slskd_track)

        # Sort by confidence score (descending), and then by size as a tie-breaker
        sorted_results = sorted(scored_results, key=lambda r: (r.confidence, r.size), reverse=True)

        # Filter out very low-confidence results to avoid bad matches.
        # Threshold at 0.63 (63%) balances false positive reduction with match rate
        # Testing showed: 0.65 → 2.2% fewer matches, 0.63 should recover ~1% while keeping safety
        confident_results = [r for r in sorted_results if r.confidence > 0.63]

        return confident_results
    
    # a version asked for in a TITLE: the word sits where a qualifier does
    # (brackets, after a dash, "live at"), not inside the song's name
    _ASKED_VERSION_PATTERNS = {
        'live': (r'[\(\[][^\)\]]*\blive\b[^\)\]]*[\)\]]', r'[-–—:]\s*live\b',
                 r'\blive\s+(?:at|from|in|version|recording)\b'),
        'remix': (r'[\(\[][^\)\]]*\b(?:remix|rmx)\b[^\)\]]*[\)\]]', r'[-–—:]\s*[^-–—:]*\b(?:remix|rmx)\b\s*$'),
        'acoustic': (r'[\(\[][^\)\]]*\b(?:acoustic|unplugged)\b[^\)\]]*[\)\]]',
                     r'[-–—:]\s*(?:acoustic|unplugged)\b', r'\bacoustic\s+version\b'),
        'instrumental': (r'[\(\[][^\)\]]*\binstrumental\b[^\)\]]*[\)\]]',
                         r'[-–—:]\s*instrumental\b', r'\binstrumental\s+version\b'),
    }

    def _title_asks_for_version(self, title: str) -> Optional[str]:
        """'live', 'remix', 'acoustic' or 'instrumental' when the title asks
        for that cut ("Wonderwall (Live)", "Song - Acoustic"); None for a
        title that only contains the word ("Live Forever")."""
        # a japanese title writes the brackets wide: 恋（Instrumental）
        lowered = unicodedata.normalize('NFKC', str(title or '')).lower()
        for version, patterns in self._ASKED_VERSION_PATTERNS.items():
            if any(re.search(p, lowered) for p in patterns):
                return version
        return None

    def _version_scan_text(self, candidate_text: str, spotify_track) -> str:
        """the candidate's text with the asked-for title, album and artist
        names taken out: what is left is where a version word means a
        version. the title comes out of the file's own name only (its base
        name, without any "(...)" of its own), the album and artists out of
        the whole path."""
        text = str(candidate_text or '').lower()
        title = re.split(r'\s*[\(\[（［【]|\s+[-–—]\s+', str(getattr(spotify_track, 'name', '') or '').strip(),
                         maxsplit=1)[0].lower().strip()
        names = [str(getattr(spotify_track, 'album', '') or '').lower().strip()]
        names += [str(a or '').lower().strip() for a in (getattr(spotify_track, 'artists', None) or [])]
        if not title:
            # "(I Can't Get No) Satisfaction". not for a short one: "Yi (Instrumental)" lost its
            # own "(Instrumental)" here, and the right file was halved as the original
            title = str(getattr(spotify_track, 'name', '') or '').lower().strip()
        for name in [title] + names:
            if len(name) >= 3:
                text = re.sub(r'(?<!\w)' + re.escape(name) + r'(?!\w)', ' ', text)
        return text

    def _path_has_album(self, candidate_text: str, album: Optional[str]) -> bool:
        """a folder of the candidate's path is the asked-for album"""
        album_norm = self.normalize_string(str(album or ''))
        if len(album_norm) < 3:
            return False
        folders = re.split(r'[/\\]', str(candidate_text or ''))[:-1]
        return any(album_norm == self.normalize_string(f) or
                   re.search(r'\b' + re.escape(album_norm) + r'\b', self.normalize_string(f))
                   for f in folders if f.strip())

    def detect_version_type(self, filename: str) -> Tuple[str, float]:
        """
        Detect version type from filename and return (version_type, penalty).
        Penalties are applied to prefer original versions over variants.
        """
        if not filename:
            return 'original', 0.0
            
        filename_lower = filename.lower()
        
        # Define version patterns and their penalties (higher penalty = lower priority)
        # radio sits first on purpose. 'edit' is one of the remix patterns below
        # and this loop stops at the first hit, so "radio edit" and "clean edit"
        # used to come back as remixes. remix is reject-on-sight, so a radio edit
        # got thrown away even when that's exactly what was asked for.
        version_patterns = {
            'radio': {
                'patterns': [r'\bradio\s*edit\b', r'\bradio\s*version\b', r'\bclean\s*edit\b'],
                'penalty': 0.08  # -8% penalty for radio edits (minor difference)
            },
            # tempo edits ahead of remix: "Slowed Edit" holds the remix word
            # 'edit', but its audio is the slowed cut, not a remix
            'slowed': {
                'patterns': [r'\bslowed\b', r'\bdaycore\b'],
                'penalty': 0.20
            },
            'sped_up': {
                'patterns': [r'\bsped\s*up\b', r'\bspeed\s*up\b', r'\bnightcore\b'],
                'penalty': 0.20
            },
            'remix': {
                'patterns': [r'\bremix\b', r'\brmx\b', r'\brework\b', r'\bedit\b(?!ion)'],
                'penalty': 0.15  # -15% penalty for remixes
            },
            'live': {
                'patterns': [r'\blive\b', r'\bconcert\b', r'\btour\b', r'\bperformance\b'],
                'penalty': 0.20  # -20% penalty for live versions
            },
            'acoustic': {
                'patterns': [r'\bacoustic\b', r'\bunplugged\b', r'\bstripped\b'],
                'penalty': 0.12  # -12% penalty for acoustic
            },
            'instrumental': {
                # "(Off Vocal)", "(Inst.)", カラオケ, インストゥルメンタル, 伴奏: how
                # Japanese and Chinese singles name the cut without the singer
                'patterns': [r'\binstrumental\b', r'\bkaraoke\b', r'\bminus one\b',
                             r'\boff[\s_-]*vocals?\b', r'[\(\[]\s*inst\b\.?[^\)\]]*[\)\]]',
                             r'オフ・?ボーカル', r'カラオケ', r'インスト(?:ゥルメンタル|ルメンタル)?', r'伴奏'],
                'penalty': 0.25  # -25% penalty for instrumentals (most different from original)
            },
            'clean': {
                # #923: bare clean/censored markers used to be invisible (only
                # "clean edit"/"radio edit" were detected), so a "(Clean)" rip
                # scored like the original. Bracket/dash-bound + explicit
                # phrases ONLY — a song title like "Mr. Clean" must never
                # match. No \bedit\b in here (that word belongs to the remix
                # patterns above and would reclassify).
                'patterns': [r'\(clean\)', r'\[clean\]', r'[-–—]\s*clean\b',
                             r'\bclean\s+version\b', r'\bcensored\b',
                             r'\bedited\s+version\b'],
                'penalty': 0.08  # same weight as radio edits (minor difference)
            },
            'extended': {
                'patterns': [r'\bextended\b', r'\bfull\s*version\b', r'\blong\s*version\b'],
                'penalty': 0.05  # -5% penalty for extended (close to original)
            },
            'demo': {
                'patterns': [r'\bdemo\b', r'\broughcut\b', r'\bunreleased\b'],
                'penalty': 0.18  # -18% penalty for demos
            },
            'explicit': {
                'patterns': [r'\bexplicit\b', r'\buncensored\b'],
                'penalty': 0.02  # -2% minor penalty (might be preferred by some)
            }
        }
        
        # Check each version type
        for version_type, config in version_patterns.items():
            for pattern in config['patterns']:
                if re.search(pattern, filename_lower):
                    return version_type, config['penalty']
        
        # No version indicators found - assume original
        return 'original', 0.0
    
    def calculate_slskd_match_confidence_enhanced(self, spotify_track: SpotifyTrack, slskd_track: TrackResult) -> Tuple[float, str]:
        """
        Enhanced version of calculate_slskd_match_confidence with version-aware scoring.
        Returns (confidence, version_type) tuple.

        STRICT VERSION MATCHING:
        - Live versions are ONLY accepted if Spotify track title contains "live" or "live version"
        - Remixes are ONLY accepted if Spotify track title contains "remix" or "mix"
        - Acoustic versions are ONLY accepted if Spotify track title contains "acoustic"
        - etc.
        """
        # Get base confidence using existing logic
        base_confidence = self.calculate_slskd_match_confidence(spotify_track, slskd_track)

        # Detect version type in Soulseek result
        candidate_text = self._candidate_text(slskd_track)
        is_youtube = getattr(slskd_track, 'username', None) == 'youtube'
        # a version word only says "this is another version" when it is not
        # part of what was asked for. the whole path was read for the words,
        # so Oasis' "Live Forever", "Live and Let Die", every track in the
        # albums "Stripped" and "Live Through This", and "Tour de France"
        # were all rejected as live or acoustic cuts: 0.00, never downloaded.
        version_type, penalty = self.detect_version_type(
            self._version_scan_text(candidate_text, spotify_track))

        # --- Base-title veto (#1626) ---
        # A shared version qualifier inflates whole-path similarity enough to
        # pass the title gate: wanted "Crystalline (Orchestral Version)" vs a
        # DIFFERENT song's "Damnation Flame (Orchestral Version)" in the right
        # artist folder scored 0.69 and cleared the accept threshold — the
        # "(Orchestral Version)" overlap pushed the title score past the 0.30
        # gate while the artist folder contributed 0.40. Compare the BARE song
        # titles instead: if both reduce to non-empty base titles that are
        # nowhere near each other, this is the wrong song no matter what the
        # folders say. Fail open — all three must hold or nothing happens:
        #   (a) the artist component matched cleanly (word-boundary hit: the
        #       similarity fallback is capped at 0.70, so >= 0.99 is exact);
        #   (b) both base titles are non-empty;
        #   (c) base-title similarity under a FLOOR, not exact inequality, so
        #       a typo'd filename never gets vetoed.
        # Same song, different version ("X" vs "X (Remastered)") reduces to
        # equal base titles and never vetoes — that call stays with the strict
        # version matching below. Skipped when the base scorer already
        # rejected (0.0), so its early-return paths are untouched.
        if base_confidence > 0.0:
            _artist_evidence = getattr(slskd_track, 'artist_score', None) or 0.0
            if _artist_evidence >= 0.99:
                # Pass the wanted artist on both sides (MAJOR-1, #1626): for
                # flat "Artist - Title" filenames — an explicitly supported
                # shape — the last segment is the whole "Artist - Title"
                # string, and without the artist the name dilutes the
                # candidate base title ("up" vs "pink floyd up"), vetoing
                # correct short-titled tracks by long-named artists.
                # strip_artist_prefix only strips on exact folded equality
                # and never returns empty, so this is fail-safe.
                _wanted_artist = (getattr(spotify_track, 'artists', None)
                                  or [''])[0]
                (_agree, _wanted_base, _cand_base,
                 _base_sim) = self.base_titles_agree(
                    spotify_track.name, candidate_text, _wanted_artist,
                    from_filename=not is_youtube)
                if not _agree:
                    logger.debug(
                        f"Base-title veto: '{spotify_track.name}' vs "
                        f"'{slskd_track.filename[:60]}' (base "
                        f"'{_wanted_base}' vs '{_cand_base}', "
                        f"sim={_base_sim:.2f})"
                    )
                    return 0.0, 'rejected_base_title_mismatch'

        # Check if Spotify track title contains version indicators
        spotify_title_lower = unicodedata.normalize('NFKC', spotify_track.name).lower()

        # The user can ask for one of these versions on purpose. When they have,
        # don't reject it for going unnamed in the source title — the source is
        # Spotify saying "radio edit" because that's the only cut it carries,
        # which is the exact case the setting exists for.
        _preferred = self._preferred_version()
        _wanted_on_purpose = bool(_preferred) and version_type == _preferred

        # A slowed / sped-up cut is its own audio in BOTH directions. The checks
        # below only reject a versioned candidate, so the plain studio file
        # scored 0.73 for "Devil Eyes - Slowed" and got imported as it.
        _wanted_version = self.detect_version_type(spotify_track.name)[0]
        # the other direction: a live, remix, acoustic or instrumental cut was
        # asked for and this file is none of those. only the candidate's own
        # version was ever checked, so asking for "Wonderwall (Live)" took the
        # studio track at 0.71. the streaming sources halve such a match; so
        # does this. a file in the asked-for album's own folder is that
        # album's track, marked or not (a live album's files rarely say live).
        _asked_version = self._title_asks_for_version(spotify_track.name)
        if (_asked_version and version_type != _asked_version and not _wanted_on_purpose
                and not self._path_has_album(candidate_text, getattr(spotify_track, 'album', None))):
            base_confidence *= 0.5
        if ((version_type in self.TEMPO_EDITS or _wanted_version in self.TEMPO_EDITS)
                and version_type != _wanted_version):
            return 0.0, 'rejected_version_mismatch'

        # STRICT VERSION MATCHING: Reject mismatched versions
        if version_type == 'live' and not _wanted_on_purpose:
            # Only accept live versions if Spotify title has live as a VERSION INDICATOR
            # Patterns: (Live), - Live, [Live], Live at, Live from, Live in, Live Version
            # NOT: words ending with 'live' like "Let Me Live" or starting like "Lively"
            live_patterns = [
                r'\(live\)',           # (Live) or (Live at Wembley)
                r'\[live\]',           # [Live]
                r'[-–—]\s*live\b',     # - Live or – Live
                r'\blive\s+at\b',      # Live at
                r'\blive\s+from\b',    # Live from
                r'\blive\s+in\b',      # Live in
                r'\blive\s+version\b', # Live Version
                r'\blive\s+recording\b' # Live Recording
            ]
            has_live_indicator = any(re.search(pattern, spotify_title_lower) for pattern in live_patterns)

            if not has_live_indicator:
                # Reject: Soulseek has live version but Spotify doesn't want it
                return 0.0, 'rejected_version_mismatch'

        elif version_type == 'remix' and not _wanted_on_purpose:
            # Only accept remixes if Spotify title has remix as a VERSION INDICATOR
            # Patterns: (Remix), - Remix, [Remix], Remix, Mix
            remix_patterns = [
                r'\(.*?(remix|mix|rmx).*?\)',  # (Remix) or (DJ Remix)
                r'\[.*?(remix|mix|rmx).*?\]',  # [Remix]
                r'[-–—]\s*(remix|mix|rmx)\b',  # - Remix
                r'\b(remix|mix|rmx)\s*$',      # Remix at end
            ]
            has_remix_indicator = any(re.search(pattern, spotify_title_lower) for pattern in remix_patterns)

            if not has_remix_indicator:
                # Reject: Soulseek has remix but Spotify wants original
                return 0.0, 'rejected_version_mismatch'

        elif version_type == 'acoustic' and not _wanted_on_purpose:
            # Only accept acoustic if Spotify title has acoustic as a VERSION INDICATOR
            acoustic_patterns = [
                r'\(.*?acoustic.*?\)',         # (Acoustic)
                r'\[.*?acoustic.*?\]',         # [Acoustic]
                r'[-–—]\s*acoustic\b',         # - Acoustic
                r'\bacoustic\s+version\b',     # Acoustic Version
            ]
            has_acoustic_indicator = any(re.search(pattern, spotify_title_lower) for pattern in acoustic_patterns)

            if not has_acoustic_indicator:
                # Reject: Soulseek has acoustic but Spotify wants original
                return 0.0, 'rejected_version_mismatch'

        elif version_type == 'instrumental' and not _wanted_on_purpose:
            # Only accept instrumental if Spotify title has instrumental as a VERSION INDICATOR
            instrumental_patterns = [
                r'\(.*?instrumental.*?\)',     # (Instrumental)
                r'\[.*?instrumental.*?\]',     # [Instrumental]
                r'[-–—]\s*instrumental\b',     # - Instrumental
                r'\binstrumental\s+version\b', # Instrumental Version
            ]
            if _wanted_version == 'instrumental':
                # asked for by one of the other names: "Song (Off Vocal)"
                instrumental_patterns.append(r'')
            has_instrumental_indicator = any(re.search(pattern, spotify_title_lower) for pattern in instrumental_patterns)

            if not has_instrumental_indicator:
                # Reject: Soulseek has instrumental but Spotify wants original
                return 0.0, 'rejected_version_mismatch'

        elif version_type in ('clean', 'radio') and not _wanted_on_purpose:
            # #2081 "Never download clean versions": prefer-explicit only
            # ranks, so a clean or radio edit still won when it was the best
            # file on offer. with this on it is not a match at all, unless the
            # wanted track is that cut itself ("Song (Radio Edit)").
            if self._exclude_clean_enabled() and _wanted_version != version_type:
                return 0.0, 'rejected_version_mismatch'

        # Apply version penalty (for matching versions, slight penalty for quality differences)
        if version_type != 'original':
            effective_penalty = penalty * 0.5  # Reduced penalty since it's a match
            # #923 "Prefer explicit versions": reshape ONLY the explicit/clean
            # axis. Explicit-marked files get a boost instead of their little
            # penalty; clean / censored / radio-edit files sink further. With
            # candidates ordered by confidence this yields the requested
            # fallback ladder — explicit, then unmarked, then clean — purely
            # through ranking: a clean edit still matches (never skipped)
            # when it's all that's on offer.
            if self._prefer_explicit_enabled():
                if version_type == 'explicit':
                    effective_penalty = -0.05
                elif version_type in ('clean', 'radio'):
                    effective_penalty += 0.10
            if _wanted_on_purpose:
                # they went and asked for this version, so it isn't a demerit.
                # a floor rather than a flat 0 so the explicit boost above still
                # stands when explicit is also the preferred one.
                effective_penalty = min(effective_penalty, 0.0)
            adjusted_confidence = max(0.0, min(1.0, base_confidence - effective_penalty))
            # Store version info on the track object for UI display
            slskd_track.version_type = version_type
            slskd_track.version_penalty = penalty
        else:
            adjusted_confidence = base_confidence
            slskd_track.version_type = 'original'
            slskd_track.version_penalty = 0.0

        return adjusted_confidence, version_type

    # the versions a user is allowed to ask for. same labels detect_version_type
    # hands back, so a preference can only ever name something the detector
    # actually produces — a typo in config turns the feature off instead of
    # silently matching nothing.
    PREFERABLE_VERSIONS = ('extended', 'radio', 'remix', 'live', 'acoustic',
                           'instrumental', 'demo', 'clean', 'explicit')
    # tempo edits: never a stand-in for the original, nor the original for them
    TEMPO_EDITS = ('slowed', 'sped_up')

    _BRACKET_GROUP = re.compile(r'[\(\[【][^\)\]】]*[\)\]】]')

    @staticmethod
    def _preferred_version() -> str:
        """The version the user asked us to favour, or '' for off.

        Off is the default and everything hangs off this being empty: with no
        preference every candidate gets the same preference term, so the sort
        tuple compares exactly like it did before and nothing moves. Never
        raises (config trouble = feature off)."""
        try:
            value = config_manager.get('soulseek.preferred_version', '') or ''
        except Exception:
            return ''
        value = str(value).strip().lower()
        return value if value in MusicMatchingEngine.PREFERABLE_VERSIONS else ''

    def base_title_of(self, text: str, artist: str = '',
                      *, from_filename: bool = False) -> str:
        """The bare song title, with everything wrapped around it removed.

        Soulseek filenames carry a lot that isn't the title — a track number, a
        vinyl side, the artist again, the release year, the format, and the
        version qualifier itself. Strip all of it and what's left is the song,
        which is the only thing worth comparing.

        ``from_filename`` gates the strips that ONLY make sense on a filename:
        the extension and the leading track number. A source title must never
        get those, because plenty of songs genuinely start with a number —
        "99 Problems" would reduce to "problems" while the candidate
        "03 - 99 Problems.flac" reduces to "99 problems", and the two sides
        would never meet. Same trap as stripping "99 Luftballons" in the
        library path resolver.
        """
        # nfkc first: full-width letters, digits and brackets become plain ones
        stem = unicodedata.normalize('NFKC', str(text or ''))
        if from_filename:
            if '/' in stem or '\\' in stem:
                stem = re.split(r'[\\/]', stem)[-1]
            stem = re.sub(r'\.[A-Za-z0-9]{2,5}$', '', stem)      # file extension
        stem = self._BRACKET_GROUP.sub(' ', stem)                # (Extended Mix), [2004], [FLAC], 【MV】
        stem = re.sub(r'\s+', ' ', stem).strip(' -_.')
        if from_filename:
            stem = strip_track_prefix(stem).strip()
        if artist:
            stem = strip_artist_prefix(stem, artist).strip(' -_.')
        if ' - ' in stem:
            head, tail = stem.rsplit(' - ', 1)
            if is_trailing_version_qualifier(tail):
                stem = head
        return self._fold_base(stem)

    @staticmethod
    def _fold_base(text: str) -> str:
        """letters and digits of every script, casefolded, accents off.

        this used to keep only a-z and 0-9 (#2329), so 魔法少女A came out as
        "a" and a cyrillic title lost everything but its english tail. the
        veto then compared those leftovers and threw out correct files.
        ascii input folds the same as before: anything that isn't a letter,
        digit or space is dropped, underscores too.
        """
        out = []
        for ch in unicodedata.normalize('NFC', text or ''):
            # accents come off latin letters only: й, ё and が keep theirs
            if not ch.isascii() and 'LATIN' in unicodedata.name(ch, ''):
                ch = ''.join(c for c in unicodedata.normalize('NFKD', ch)
                             if unicodedata.category(c) != 'Mn')
            out.append(ch)
        t = ''.join(out).casefold()
        t = re.sub(r'[^\w ]', '', t).replace('_', '')
        return re.sub(r' {2,}', ' ', t).strip()

    @staticmethod
    def _bracket_titles(text: str) -> list:
        """titles given in brackets, like the translation in
        "Когда душе твоей больно (When Your Soul Hurts)". version words
        ("Remastered", "Live") are not titles and are left out."""
        out = []
        t = unicodedata.normalize('NFKC', str(text or ''))
        for m in MusicMatchingEngine._BRACKET_GROUP.finditer(t):
            inner = m.group(0)[1:-1].strip()
            if not inner or is_trailing_version_qualifier(inner):
                continue
            folded = MusicMatchingEngine._fold_base(inner)
            if len(folded) >= 3:
                out.append(folded)
        return out

    @staticmethod
    def _main_nonlatin_run(base: str) -> str:
        """the longest stretch of non-latin letters in a folded base title
        (spaces inside the stretch kept). "魔法少女a" gives "魔法少女",
        "когда душе твоей больно arknights image song" gives the russian
        part. empty when the title is all latin."""
        best = ''
        cur = []
        for ch in base or '':
            if ch.isalpha() and not ch.isascii() and 'LATIN' not in unicodedata.name(ch, ''):
                cur.append(ch)
            elif ch == ' ' and cur:
                cur.append(ch)
            else:
                run = ''.join(cur).strip()
                if len(run) > len(best):
                    best = run
                cur = []
        run = ''.join(cur).strip()
        if len(run) > len(best):
            best = run
        return best

    def base_titles_agree(self, wanted_name: str, candidate_text: str,
                          artist: str = '', *, from_filename: bool = False,
                          floor: float = 0.30) -> tuple:
        """(agree, wanted_base, candidate_base, best_sim) for the base-title
        veto. agree is False only when the bare titles are nowhere near
        each other. one side reducing to nothing never disagrees (fail
        open). a title whose main non-latin part shows up in the candidate
        agrees (#2329): youtube and soulseek names wrap the song in the
        artist, feat credits and labels, and that drags the ratio under
        the floor even when the song is right there. a bracketed alternate
        title (a translation) counts as a wanted title too."""
        wanted_base = self.base_title_of(wanted_name, artist)
        cand_base = self.base_title_of(candidate_text, artist,
                                       from_filename=from_filename)
        if not wanted_base or not cand_base:
            return True, wanted_base, cand_base, 1.0
        wanted_forms = [wanted_base]
        # only a title with non-latin letters in it gets the extra forms, so
        # all-latin titles veto exactly as before: the bare part before a
        # " - tail" (game, show, album), and a bracketed title in another
        # script (the translation)
        own_run = self._main_nonlatin_run(wanted_base)
        if own_run:
            nfkc = unicodedata.normalize('NFKC', str(wanted_name or ''))
            bare = self._BRACKET_GROUP.sub(' ', nfkc)
            if ' - ' in bare:
                head_text = bare.split(' - ', 1)[0]
                if artist:
                    head_text = strip_artist_prefix(head_text, artist)
                head = self._fold_base(head_text)
                if head and head != wanted_base:
                    wanted_forms.append(head)
            for alt in self._bracket_titles(wanted_name):
                if not self._main_nonlatin_run(alt):
                    wanted_forms.append(alt)
        best = 0.0
        for form in wanted_forms:
            best = max(best, acceleration.ratio(form, cand_base))
        if best >= floor:
            return True, wanted_base, cand_base, best
        # a file name with more than one " - " part keeps the song title in the
        # last one: "07 Artist feat. Guest - tv off", "Artist - Release - 05 -
        # Drift". the whole name drags the ratio under the floor (the feat
        # credit stops the artist prefix coming off, the release sits in the
        # middle), so the right file was vetoed. the last part is compared
        # too; a different song still disagrees there, so the veto stands
        # for it (#1626's "damnation flame" vs "crystalline").
        if from_filename:
            stem = re.split(r'[\\/]', str(candidate_text or ''))[-1]
            stem = re.sub(r'\.[A-Za-z0-9]{2,5}$', '', stem)
            if ' - ' in stem:
                tail = self.base_title_of(stem.rsplit(' - ', 1)[1], artist, from_filename=True)
                if tail:
                    for form in wanted_forms:
                        sim = acceleration.ratio(form, tail)
                        if sim >= floor:
                            return True, wanted_base, tail, sim
        # the main non-latin run, spaces ignored, inside the candidate
        squashed = cand_base.replace(' ', '')
        for form in wanted_forms:
            run = self._main_nonlatin_run(form).replace(' ', '')
            if len(run) >= 2 and run in squashed:
                return True, wanted_base, cand_base, best
        return False, wanted_base, cand_base, best

    def title_is_the_song(self, wanted_name: str, candidate_title: str, artist: str = '') -> bool:
        """Does a source's title name the wanted song by itself, whatever artist
        and length say? Another song of the artist in the same length is what
        those two let through. Alike without its brackets, guests and version
        (and not by letters alone, #769), or all of it inside the longer title of
        an upload; and not the next one of a row ("Song 2").

        Of 5000 downloads from the stores the right ones were at 0.53 and more,
        another song at 0.46 and less. Two alphabets ("Судно", "Sudno") can't be
        told apart by letters, that is up to the artist and the length."""
        if self._names_the_song(wanted_name, candidate_title, artist):
            return True
        # what an uploader writes around it: "03. Song", "Song 4K"
        bare = _UPLOAD_NOISE.sub(' ', _UPLOAD_NUMBER.sub('', candidate_title or '')).strip()
        if bare and bare != (candidate_title or '').strip() and self._names_the_song(wanted_name, bare, artist):
            return True
        # a store may call a movement by its own name, without the work
        movement = _MOVEMENT_NUMBER.sub('', re.split(r':\s+', wanted_name or '')[-1])
        return bool(movement) and movement != (wanted_name or '') and acceleration.ratio(
            bare_name(movement), bare_name(_MOVEMENT_NUMBER.sub('', candidate_title or ''))) >= 0.9

    def _names_the_song(self, wanted_name: str, candidate_title: str, artist: str) -> bool:
        if is_cross_script_mismatch(bare_name(wanted_name), bare_name(candidate_title)):
            return True
        if another_number(wanted_name, candidate_title):
            return False
        agree, _wanted, _found, alike = self.base_titles_agree(wanted_name, candidate_title, artist, floor=0.5)
        if agree and alike < 0.5:       # the title in its own script stands in the candidate's
            return True
        wanted, found = bare_name(wanted_name), bare_name(candidate_title)
        alike = max(alike, acceleration.ratio(wanted, found))
        words = set(re.findall(r'\w+', wanted))
        return (alike >= 0.5 and titles_plausibly_same(wanted, found, alike)
                or bool(words) and words <= set(re.findall(r'\w+', found)))

    def preferred_match_ids(self, spotify_track, results, preferred: str) -> set:
        """ids of the candidates that really are the asked-for version OF THIS TRACK.

        Carrying the label is not enough. "Song Two (Extended Mix)" is an
        extended mix, just not of the song we're after, and with the preference
        ranked above confidence it would beat the correct track outright.

        Confidence cannot tell those apart — it scores the whole file PATH with
        fuzzy string similarity, and real Soulseek paths are mostly noise
        ("@@dl/", "[FLAC]", "VA/Compilation Vol 3/"). Measured against 'Song'
        the right file scored 0.751 and an impostor 0.743, eight thousandths
        apart, while genuine matches in messy folders scored no better than
        wrong ones. Every threshold over those numbers either fired on the
        wrong song or never fired at all.

        So compare the TITLE instead of the path: reduce both sides to the bare
        song name and require them to be equal. "01 - Song (Extended Mix)",
        "A1 Song (Extended Mix)" and "VA/.../12 - Artist - Song (Extended Mix)"
        all reduce to "song"; "Song Two", "The Song" and "Another Song" don't.
        Exact equality, so there is no threshold to get wrong.
        """
        if not preferred or not results:
            return set()
        artist = ''
        try:
            artists = getattr(spotify_track, 'artists', None) or []
            artist = str(artists[0]) if artists else ''
        except Exception:
            artist = ''
        try:
            wanted = self.base_title_of(getattr(spotify_track, 'name', ''), artist)
        except Exception:
            return set()
        if not wanted:
            return set()
        matches = set()
        for r in results:
            if getattr(r, 'version_type', 'original') != preferred:
                continue
            try:
                is_youtube = getattr(r, 'username', None) == 'youtube'
                if self.base_title_of(self._candidate_text(r), artist,
                                      from_filename=not is_youtube) == wanted:
                    matches.add(id(r))
            except Exception:
                continue
        return matches

    @staticmethod
    def _exclude_clean_enabled() -> bool:
        """The 'Never download clean versions' sub-setting (#2081). Like its
        sibling it only means something while explicit content is allowed:
        with explicit blocked, the clean cut is the one that is wanted.
        Never raises (config trouble = feature off)."""
        try:
            return bool(config_manager.get('content_filter.exclude_clean', False)) and \
                bool(config_manager.get('content_filter.allow_explicit', True))
        except Exception:
            return False

    @staticmethod
    def _prefer_explicit_enabled() -> bool:
        """The 'Prefer explicit versions' sub-setting (#923). Only meaningful
        while explicit content is allowed at all — with the content filter
        blocking explicit, preferring it would be a contradiction, so the
        parent toggle wins. Never raises (config trouble = feature off)."""
        try:
            return bool(config_manager.get('content_filter.prefer_explicit', False)) and \
                bool(config_manager.get('content_filter.allow_explicit', True))
        except Exception:
            return False
    
    def find_best_slskd_matches_enhanced(self, spotify_track: SpotifyTrack, slskd_results: List[TrackResult],
                                          max_peer_queue: int = 0) -> List[TrackResult]:
        """
        Enhanced version of find_best_slskd_matches with version-aware scoring.
        Returns candidates sorted by adjusted confidence (preferring originals).

        Args:
            max_peer_queue: Skip peers with queue longer than this (0 = no limit)
        """
        if not slskd_results:
            return []

        # Apply queue filter if configured
        if max_peer_queue > 0:
            filtered = [r for r in slskd_results if r.queue_length <= max_peer_queue]
            # Fall back to unfiltered if everything got removed (rare files)
            if filtered:
                slskd_results = filtered

        scored_results = []
        for slskd_track in slskd_results:
            # Use enhanced confidence calculation
            confidence, version_type = self.calculate_slskd_match_confidence_enhanced(spotify_track, slskd_track)

            # Store the adjusted confidence and version info
            slskd_track.confidence = confidence
            slskd_track.version_type = getattr(slskd_track, 'version_type', 'original')
            scored_results.append(slskd_track)

        # Sort by requested version, confidence, version preference, peer quality, size
        _preferred = self._preferred_version()
        # Which candidates are genuinely the asked-for version OF THIS TRACK.
        # Empty set when the feature is off, so nothing below can fire.
        _preferred_ids = self.preferred_match_ids(spotify_track, scored_results, _preferred)
        # Stamped on the file, not kept in a local set. Sorting here is not the
        # last word: the download walk re-sorts this exact list later
        # (core.downloads.candidates.order_candidates) and would otherwise drop
        # the preference on the floor and take the plain version anyway. The
        # attribute is the one place both sorts read the answer from.
        for _r in scored_results:
            _r.preferred_version_hit = id(_r) in _preferred_ids

        def sort_key(r):
            # Zeroth: the version the user actually asked for wins outright.
            # With no preference set this is 0 for every candidate, so the
            # tuple compares exactly as it did before and nothing reorders —
            # that's what makes the setting safe to ship off by default.
            preferred_hit = 1 if getattr(r, 'preferred_version_hit', False) else 0
            # Primary: confidence score
            # Secondary: prefer originals (original=0, others=penalty value for tie-breaking)
            version_priority = 0.0 if r.version_type == 'original' else getattr(r, 'version_penalty', 0.1)
            # Tertiary: peer quality (upload speed, queue, free slots)
            peer_quality = r.quality_score
            # then the album's own release over a best-of copy of the same song
            album_match = getattr(r, 'album_match', 0) or 0
            # Quaternary: file size
            return (preferred_hit, r.confidence, -version_priority, album_match, peer_quality, r.size)

        sorted_results = sorted(scored_results, key=sort_key, reverse=True)

        # Filter out very low-confidence results
        # Threshold at 0.58 (58%) to prevent false positives while maintaining good match rate
        # Testing showed: 0.60 was slightly too strict, 0.58 balances accuracy and recall
        confident_results = [r for r in sorted_results if r.confidence > 0.58]
        
        # Debug logging for troubleshooting
        if scored_results and not confident_results:
            logger.debug(f"Found {len(scored_results)} scored results but none met confidence threshold 0.58")
            for i, result in enumerate(sorted_results[:3]):  # Show top 3
                logger.debug(f"   {i+1}. {result.confidence:.3f} - {getattr(result, 'version_type', 'unknown')} - {result.filename[:60]}...")
        elif confident_results:
            logger.debug(f"{len(confident_results)} results passed confidence threshold 0.58")
            for i, result in enumerate(confident_results[:3]):  # Show top 3
                logger.debug(f"   {i+1}. {result.confidence:.3f} - {getattr(result, 'version_type', 'unknown')} - {result.filename[:60]}...")

        return confident_results
    
    def calculate_album_confidence(self, spotify_album, plex_album_info: Dict[str, Any]) -> float:
        """Calculate confidence score for album matching"""
        if not spotify_album or not plex_album_info:
            return 0.0
        
        score = 0.0
        
        # 1. Album name similarity (40% weight)
        spotify_album_clean = self.clean_album_name(spotify_album.name)
        plex_album_clean = self.clean_album_name(plex_album_info['title'])
        
        name_similarity = self.similarity_score(spotify_album_clean, plex_album_clean)
        score += name_similarity * 0.4
        
        # 2. Artist similarity (40% weight)
        if spotify_album.artists and plex_album_info.get('artist'):
            spotify_artist_clean = self.clean_artist(spotify_album.artists[0])
            plex_artist_clean = self.clean_artist(plex_album_info['artist'])
            
            artist_similarity = self.similarity_score(spotify_artist_clean, plex_artist_clean)
            score += artist_similarity * 0.4
        
        # 3. Track count similarity (10% weight)
        spotify_track_count = getattr(spotify_album, 'total_tracks', 0)
        plex_track_count = plex_album_info.get('track_count', 0)
        
        if spotify_track_count > 0 and plex_track_count > 0:
            # Calculate track count similarity (perfect match = 1.0, close matches get partial credit)
            track_diff = abs(spotify_track_count - plex_track_count)
            if track_diff == 0:
                track_similarity = 1.0
            elif track_diff <= 2:  # Allow for slight differences (bonus tracks, etc.)
                track_similarity = 0.8
            elif track_diff <= 5:
                track_similarity = 0.5
            else:
                track_similarity = 0.2
            
            score += track_similarity * 0.1
        
        # 4. Year similarity bonus (10% weight)
        spotify_year = spotify_album.release_date[:4] if spotify_album.release_date else None
        plex_year = str(plex_album_info.get('year', '')) if plex_album_info.get('year') else None
        
        if spotify_year and plex_year:
            if spotify_year == plex_year:
                score += 0.1  # Perfect year match
            elif abs(int(spotify_year) - int(plex_year)) <= 1:
                score += 0.05  # Close year match (remaster, etc.)
        
        return min(score, 1.0)  # Cap at 1.0
    
    def find_best_album_match(self, spotify_album, plex_albums: List[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], float]:
        """Find the best matching album from Plex candidates"""
        if not plex_albums:
            return None, 0.0
        
        best_match = None
        best_confidence = 0.0
        
        for plex_album in plex_albums:
            confidence = self.calculate_album_confidence(spotify_album, plex_album)
            
            if confidence > best_confidence:
                best_confidence = confidence
                best_match = plex_album
        
        # Only return matches above confidence threshold
        if best_confidence >= 0.8:  # High threshold for album matching
            return best_match, best_confidence
        else:
            return None, best_confidence
