"""Real temporary audio exercises partial writes and aborted atomic saves."""
import shutil
import subprocess

import pytest
from mutagen import File

from core.tag_writer import read_tag_field, write_tag_fields


@pytest.fixture(params=['flac', 'opus'])
def audio_path(request, tmp_path):
    if not shutil.which('ffmpeg'):
        pytest.skip('ffmpeg is needed to synthesize temporary audio')
    path = tmp_path / ('sample.' + request.param)
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                    'sine=frequency=440:duration=0.15', str(path)], check=True)
    audio = File(path)
    audio['album'] = ['Original']
    audio['title'] = ['Keep title']
    audio['tracknumber'] = ['2']
    audio.save()
    return str(path)


def test_one_field_reads_and_sets_opus_without_changing_other_fields(audio_path):
    assert read_tag_field(File(audio_path), 'album') == 'Original'
    assert write_tag_fields(audio_path, {'album': 'Reviewed'})['success'] is True
    assert File(audio_path)['album'] == ['Reviewed']
    assert File(audio_path)['title'] == ['Keep title']


def test_number_writes_reach_opus_and_preserve_text(audio_path):
    """the number tags Re-tag writes for Track Number Repair"""
    assert write_tag_fields(audio_path, {'track_number': 7, 'total_tracks': 12,
                                         'disc_number': 2, 'total_discs': 3})['success'] is True
    audio = File(audio_path)
    from core.tag_writer import read_number_pair
    assert read_number_pair(audio, 'track') == (7, 12)
    assert read_number_pair(audio, 'disc') == (2, 3)
    assert audio['title'] == ['Keep title']
    assert audio['album'] == ['Original']


def test_an_aborted_save_is_reported_and_changes_nothing(audio_path, monkeypatch):
    monkeypatch.setattr('core.metadata.common.save_audio_file', lambda *_a: False)
    assert write_tag_fields(audio_path, {'track_number': 7, 'album': 'Reviewed'})['success'] is False
    assert File(audio_path)['tracknumber'] == ['2']
    assert File(audio_path)['album'] == ['Original']


def test_selected_field_writer_only_changes_requested_field(audio_path):
    from core import tag_writer
    assert hasattr(tag_writer, 'write_tag_fields'), 'shared partial writer is missing'
    result = tag_writer.write_tag_fields(audio_path, {'album': 'Reviewed'})
    assert result['success'] is True
    assert File(audio_path)['album'] == ['Reviewed']
    assert File(audio_path)['title'] == ['Keep title']
