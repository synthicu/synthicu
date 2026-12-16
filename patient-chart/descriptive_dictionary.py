"""Bounded descriptive metadata, separate from the visible table/field contract.

The source's string-version dictionary and an older dictionary format coexist.
Legacy normalization is byte-for-byte stable for existing immutable snapshots.
Unknown metadata never grants access to another source table or column.
"""
from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import unicodedata

DICTIONARY_VERSION = 1
MAX_DICTIONARY_BYTES = 2 * 1024 * 1024
TABLES = frozenset(('patients', 'admissions', 'discharges', 'chart_events',
    'lab_results', 'orders', 'micro_results', 'imaging_reports',
    'medication_administrations', 'prescriptions', 'prescription_holds', 'dose_omissions', 'allergies', 'fluid_io', 'procedures', 'conditions', 'notes'))
SECTIONS = frozenset(('tables', 'items', 'item_categories', 'units', 'chart_sources',
    'oxygen_devices', 'ventilation_modes', 'cam_icu_results', 'prone_positions',
    'gcs_verbal_text', 'gcs_total_text', 'gas_sample_types', 'abnormal_flags',
    'order_types', 'order_keys', 'drugs', 'routes', 'fluid_directions',
    'fluid_categories', 'procedures', 'conditions', 'condition_clinical_statuses',
    'condition_verifications', 'specimens', 'organisms', 'micro_stages',
    'susceptibility_codes', 'imaging_modalities', 'imaging_findings', 'note_types',
    'author_roles', 'admit_sources', 'discharge_statuses', 'row_statuses', 'sexes', 'prescription_kinds', 'prescription_stop_reasons', 'prescription_hold_reasons', 'prescription_protocols',
    'prescription_schedules', 'omission_codes', 'allergy_keys', 'allergy_reactions', 'allergy_criticalities',
    'allergy_verifications', 'allergy_recorders',
    # The text vocabularies that items name for their value_text (a missing one shows its values as raw keys under
    # an "invalid or unsupported" notice). Listed, not read from the file:
    # an unknown section never widens what is loaded.
    'air_leak_results', 'arrest_rhythms', 'blood_film_findings', 'comfort_checks', 'crrt_circuit_events',
    'defibrillation_energies', 'deterioration_review_decisions', 'ecg_rhythms', 'ecmo_decisions', 'ecmo_referrals',
    'end_of_life_events', 'family_meeting_purposes', 'haematology_reviews', 'line_check_results', 'ng_film_reads',
    'pcr_results', 'pleural_appearances', 'restart_review_results', 'tracheostomy_weaning_steps', 'yes_no'))
# These are presentation bindings only, not a schema discovered from metadata.
CODED_FIELDS = {
    'patients': ('sex', 'comorbidities'), 'admissions': ('admit_source',),
    'discharges': ('discharge_status',),
    'chart_events': ('item_key', 'value_text', 'unit', 'source'),
    'lab_results': ('item_key', 'value_text', 'unit', 'abnormal_flag'),
    'orders': ('order_type', 'order_key'),
    'micro_results': ('specimen_type', 'stage', 'organism_key', 'susceptibilities'),
    'imaging_reports': ('modality', 'coded_findings'),
    'medication_administrations': ('drug_key', 'route', 'dose_unit', 'rate_unit'),
    'prescriptions': ('drug_key', 'kind', 'route', 'dose_unit', 'max_unit', 'rate_unit', 'conc_unit', 'additive_drug_key', 'additive_unit', 'protocol_key', 'stop_reason', 'schedule'),
    'prescription_holds': ('reason',),
    'dose_omissions': ('omission_code',),
    'allergies': ('allergy_key', 'reaction', 'criticality', 'verification', 'recorder_role'),
    'fluid_io': ('direction', 'category'), 'procedures': ('procedure_key',),
    'conditions': ('condition_key', 'clinical_status', 'verification'),
    'notes': ('note_type', 'author_role'),
}
CODED_COLUMNS = frozenset(f'{table}.{field}' for table, fields in CODED_FIELDS.items()
                          for field in (*fields, 'status'))
WARNING_CODES = frozenset(('invalid_entries', 'invalid_file_metadata', 'unsupported_vocabulary'))


class DictionaryError(ValueError):
    pass


def _text(value, *, limit=1024, empty=True):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value) or any(ord(c) < 32 for c in value):
        raise DictionaryError('Malformed descriptive dictionary text.')
    return value


def _safe_json(value, depth=0):
    if depth > 32:
        raise DictionaryError('Descriptive dictionary nesting is too deep.')
    if isinstance(value, dict):
        if len(value) > 10000:
            raise DictionaryError('Descriptive dictionary section is too large.')
        for key, child in value.items():
            _text(key, limit=256)
            _safe_json(key, depth + 1)
            _safe_json(child, depth + 1)
    elif isinstance(value, list):
        if len(value) > 10000:
            raise DictionaryError('Descriptive dictionary list is too large.')
        for child in value:
            _safe_json(child, depth + 1)
    elif isinstance(value, str):
        try:
            value.encode('utf-8')
        except UnicodeError:
            raise DictionaryError('Invalid descriptive dictionary Unicode.') from None
    elif isinstance(value, float) and not math.isfinite(value):
        raise DictionaryError('Nonfinite descriptive dictionary value.')
    elif value is not None and not isinstance(value, (str, bool, int, float)):
        raise DictionaryError('Unsupported descriptive dictionary value.')


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _legacy(value):
    # Keep old snapshots' canonical normalization and validation unchanged.
    if 'status' in value:
        if set(value) != {'status', 'version', 'items'} or value['status'] not in ('absent', 'loaded'):
            raise DictionaryError('Unsupported descriptive dictionary contract.')
        if value['status'] == 'absent':
            if type(value['version']) is not int or value['version'] != 1 or value['items'] != {}:
                raise DictionaryError('Unsupported descriptive dictionary contract.')
            return {'status': 'absent', 'version': 1, 'items': {}}
        value = {'version': value['version'], 'items': value['items']}
    if set(value) != {'version', 'items'} or type(value['version']) is not int or value['version'] != 1:
        raise DictionaryError('Unsupported descriptive dictionary version or fields.')
    items = value['items']
    if not isinstance(items, dict) or len(items) > 10000:
        raise DictionaryError('Unsupported descriptive dictionary size or type.')
    for key, item in items.items():
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,256}', key):
            raise DictionaryError('Unsupported descriptive dictionary key.')
        if not isinstance(item, dict) or not set(item) <= {'name', 'unit', 'display_unit', 'category'}:
            raise DictionaryError('Unsupported descriptive dictionary item fields.')
        for text in item.values():
            if text is not None:
                _text(text, limit=256)
    return {'status': 'loaded', 'version': 1, 'items': deepcopy(items)}


def _entry(section, entry):
    """Historical canonical normalization: do not tighten stored identities.

    New source entries are checked by _display_entry first. Existing snapshots
    retain their exact bytes here; their display DTO is sanitized separately.
    """
    if not isinstance(entry, dict) or 'display_order' not in entry:
        raise DictionaryError('Malformed descriptive dictionary entry.')
    # Labels are escaped display text, not identifiers or executable rules.
    # Keep accepted snapshot strings exact; missing/nontext names display the raw
    # key through the frontend fallback. Total JSON size remains bounded.
    name = entry.get('name') if isinstance(entry.get('name'), str) else ''
    order = entry['display_order']
    if type(order) is not int or not 0 <= order <= 1000000:
        raise DictionaryError('Malformed descriptive dictionary display order.')
    result = {'name': name, 'display_order': order}
    fields = {'units': ('display',), 'routes': ('abbreviation',),
              'item_categories': ('table',),
              'items': ('unit', 'display_unit', 'table', 'category', 'value_text_vocabulary'),
              'coded_columns': ('vocabulary', 'list_separator', 'pair_separator', 'pair_vocabulary', 'vocabulary_per_item')}.get(section, ())
    for field in fields:
        if field in entry:
            if entry[field] is None:
                # Optional decoder clauses are absent when null. Descriptive
                # nulls remain null so normalization is idempotent.
                if section != 'coded_columns':
                    result[field] = None
            elif section == 'coded_columns':
                result[field] = _text(entry[field], limit=256)
            elif isinstance(entry[field], str):
                result[field] = entry[field]
            else:
                result[field] = None
    if section == 'items':
        if not {'unit', 'display_unit', 'table', 'category', 'decimals'} <= entry.keys():
            raise DictionaryError('Malformed descriptive dictionary item metadata.')
        decimals = entry['decimals']
        if decimals is not None and (type(decimals) is not int or not 0 <= decimals <= 20):
            raise DictionaryError('Malformed descriptive dictionary decimal places.')
        result['decimals'] = decimals
    if section == 'coded_columns':
        if ('vocabulary' in result) == ('vocabulary_per_item' in result):
            raise DictionaryError('Malformed descriptive dictionary column decoder.')
        if 'vocabulary_per_item' in result and result['vocabulary_per_item'] != 'value_text_vocabulary':
            raise DictionaryError('Unsupported per-item dictionary decoder.')
        for field in ('list_separator', 'pair_separator'):
            if field in result and not 1 <= len(result[field]) <= 8:
                raise DictionaryError('Malformed descriptive dictionary separator.')
        if ('pair_separator' in result) != ('pair_vocabulary' in result):
            raise DictionaryError('Incomplete descriptive dictionary pair decoder.')
        if 'pair_separator' in result and 'list_separator' not in result:
            raise DictionaryError('Incomplete descriptive dictionary list decoder.')
    # usual medicines, panel memberships and invalid flags are intentionally not
    # interpreted: rows and existing lifecycle rules remain authoritative.
    return result


def _display_text(value, limit, empty=False):
    """Pinned v1 human text rules, counted in Unicode code points.

    These rules deliberately do not apply to identifiers or separators. Format
    characters such as emoji ZWJ are not Unicode control characters (Cc).
    """
    if (not isinstance(value, str) or len(value) > limit or (not empty and not value)
            or value != value.strip()
            or any(unicodedata.category(c) in ('Cc', 'Cs') or c in '\u2028\u2029' for c in value)):
        raise DictionaryError('Invalid descriptive display text.')


def _display_entry(section, entry):
    if not isinstance(entry, dict):
        raise DictionaryError('Malformed descriptive dictionary entry.')
    _display_text(entry.get('name'), 80)
    if 'description' in entry:
        _display_text(entry['description'], 400)
    if section == 'units':
        _display_text(entry.get('display'), 16, empty=True)
    if section == 'routes':
        _display_text(entry.get('abbreviation'), 16)
    if section == 'items':
        _display_text(entry.get('display_unit'), 16, empty=True)
    # Key references are not human labels: an empty key is valid, and these
    # retain their existing technical size bound rather than the name limit.
    references = {
        'items': ('unit', 'table', 'category', 'value_text_vocabulary'),
        'item_categories': ('table',), 'order_keys': ('order_type',),
        'drugs': ('usual_route', 'usual_unit'), 'fluid_categories': ('direction',),
        'coded_columns': ('vocabulary', 'vocabulary_per_item', 'pair_vocabulary'),
    }.get(section, ())
    for field in references:
        if field in entry:
            _text(entry[field], limit=256)
    if section in ('items', 'item_categories') and entry.get('table') not in TABLES:
        raise DictionaryError('Unsupported descriptive table reference.')
    if section == 'order_keys' and 'items' in entry:
        if not isinstance(entry['items'], list):
            raise DictionaryError('Malformed descriptive item list.')
        for key in entry['items']:
            _text(key, limit=256)
    if section == 'row_statuses' and 'invalid' in entry and type(entry['invalid']) is not bool:
        raise DictionaryError('Malformed descriptive status metadata.')
    if section == 'coded_columns':
        for field in ('list_separator', 'pair_separator'):
            if field in entry:
                _text(entry[field], limit=8, empty=False)
    return _entry(section, entry)


def _warnings(value):
    warnings = value.get('warnings', [])
    if (not isinstance(warnings, list) or any(not isinstance(code, str) or code not in WARNING_CODES for code in warnings)
            or warnings != sorted(set(warnings)) or ('warnings' in value and not warnings)):
        raise DictionaryError('Malformed stored descriptive warnings.')
    return set(warnings)


def _unsupported(value, version):
    if not isinstance(version, str) or not version or len(version) > 64 or any(ord(c) < 32 for c in version):
        version = ('missing' if 'dictionary_version' not in value else
                   'null' if version is None else
                   'empty' if version == '' else
                   'integer' if type(version) is int else
                   'boolean' if type(version) is bool else
                   'number' if isinstance(version, float) else
                   'text' if isinstance(version, str) else 'unsupported type')
    return {'status': 'unsupported', 'version': version, 'format': 'visible-v1', 'items': {}, 'sections': {}, 'coded_columns': {}, 'contentSha256': _digest(value)}


def validate_dictionary(value, *, source_format=False):
    if value is None:
        return {'status': 'absent', 'version': 1, 'items': {}}
    if not isinstance(value, dict):
        raise DictionaryError('Unsupported descriptive dictionary contract.')
    _safe_json(value)
    if len(json.dumps(value, ensure_ascii=False).encode()) > MAX_DICTIONARY_BYTES:
        raise DictionaryError('Unsupported descriptive dictionary size.')
    if not source_format and 'dictionary_version' not in value and value.get('format') == 'visible-v1':
        # Revalidate normalized snapshots without regenerating their content hash.
        required = {'status', 'version', 'format', 'items', 'sections', 'coded_columns', 'contentSha256'}
        if set(value) - {'warnings'} != required or value['status'] not in ('loaded', 'unsupported') or not re.fullmatch(r'[0-9a-f]{64}', str(value['contentSha256'])):
            raise DictionaryError('Malformed stored descriptive dictionary.')
        warnings = _warnings(value)
        version = _text(value['version'], limit=64, empty=False)
        if value['status'] == 'unsupported':
            if warnings or version == '1' or any(value[k] != {} for k in ('items', 'sections', 'coded_columns')):
                raise DictionaryError('Malformed unsupported descriptive dictionary.')
            return deepcopy(value)
        if version != '1' or not isinstance(value['sections'], dict) or set(value['sections']) - (SECTIONS - {'items'}):
            raise DictionaryError('Malformed stored descriptive dictionary sections.')
        raw = {'dictionary_version': version, 'items': value['items'], **value['sections'], 'coded_columns': value['coded_columns']}
        normalized = _visible(raw, value['contentSha256'], display_validation=False)
        if warnings:
            normalized['warnings'] = sorted(warnings)
        if normalized != value:
            raise DictionaryError('Noncanonical stored descriptive dictionary.')
        return normalized
    if 'dictionary_version' in value or source_format:
        version = value.get('dictionary_version')
        # Only the exact source string version is implemented. Descriptive
        # label/description values are optional and never interpret patient data.
        if type(version) is not str or version != '1':
            return _unsupported(value, version)
        return _visible(value, _digest(value))
    if set(value) in ({'version', 'items'}, {'status', 'version', 'items'}):
        return _legacy(value)
    return _unsupported(value, None)


def _visible(value, digest, *, display_validation=True):
    sections, items, columns = {}, {}, {}
    warnings = set()
    if display_validation:
        for field, limit in (('label', 80), ('description', 400)):
            if field in value:
                try:
                    _display_text(value[field], limit)
                except DictionaryError:
                    warnings.add('invalid_file_metadata')
    for section in sorted(SECTIONS | {'coded_columns'}):
        if section not in value:
            continue
        entries = value[section]
        if not isinstance(entries, dict):
            raise DictionaryError('Malformed descriptive dictionary section.')
        target = {}
        for key, entry in entries.items():
            _text(key, limit=256)
            if section == 'coded_columns' and key not in CODED_COLUMNS:
                continue
            if section == 'tables' and key not in TABLES:
                continue
            try:
                normalized = _display_entry(section, entry) if display_validation else _entry(section, entry)
            except DictionaryError:
                if not display_validation:
                    raise
                warnings.add('invalid_entries')
                continue
            if section in ('items', 'item_categories') and normalized.get('table') not in TABLES:
                continue
            target[key] = normalized
        if section == 'items':
            items = target
        elif section == 'coded_columns':
            columns = target
        else:
            sections[section] = target
    result = {'status': 'loaded', 'version': '1', 'format': 'visible-v1', 'items': items,
            'sections': sections, 'coded_columns': columns, 'contentSha256': digest}
    if warnings:
        result['warnings'] = sorted(warnings)
    return result


def _display_dictionary(dictionary):
    """Sanitize old snapshots for display without renormalizing their identity."""
    result = deepcopy(dictionary)
    if result.get('format') != 'visible-v1' or result['status'] != 'loaded':
        return result
    warnings = set(result.get('warnings', []))
    mappings = [('items', result['items']), ('coded_columns', result['coded_columns']), *result['sections'].items()]
    for section, entries in mappings:
        for key, entry in list(entries.items()):
            try:
                _display_entry(section, entry)
            except DictionaryError:
                del entries[key]
                warnings.add('invalid_entries')
    if warnings:
        result['warnings'] = sorted(warnings)
    return result


def dictionary_for_rows(dictionary, tables, history):
    """Serve metadata for available keys only, retaining full metadata internally.

The caller passes already masked, same-stay, cutoff-filtered rows. Vocabularies
cannot create patient facts, groups, suggestions, or source-column access.
    """
    dictionary = _display_dictionary(dictionary)
    result = deepcopy(dictionary)
    if dictionary['status'] in ('absent', 'unsupported'):
        return result
    rows = {table: [*tables.get(table, []), *history.get(table, [])] for table in TABLES}
    item_keys = {row['item_key'] for table in ('chart_events', 'lab_results') for row in rows[table]
                 if dictionary.get('format') != 'visible-v1'
                 or dictionary['items'].get(row['item_key'], {}).get('table') == table}
    result['items'] = {key: value for key, value in result['items'].items() if key in item_keys}
    if dictionary.get('format') != 'visible-v1' or dictionary['status'] != 'loaded':
        return result
    used = {section: set() for section in SECTIONS}
    # A vocabulary can be served only if this dictionary holds it: a snapshot stored before a section was listed (10 Nov
    # 2026: the 20 text vocabularies) holds none, and its values must still raise the notice, not show raw keys silently.
    held = set(dictionary['sections']) | {'items'}
    used['items'].update(item_keys)
    used['tables'].update(table for table, values in rows.items() if values)
    for item in result['items'].values():
        used['item_categories'].add(item['category'])
    columns = {}
    for qualified, spec in dictionary['coded_columns'].items():
        table, field = qualified.split('.')
        if not rows[table]:
            continue
        columns[qualified] = deepcopy(spec)
        for row in rows[table]:
            raw = row.get(field)
            if raw is None or not isinstance(raw, str):
                continue
            vocabulary = spec.get('vocabulary')
            if spec.get('vocabulary_per_item'):
                vocabulary = dictionary['items'].get(row.get('item_key'), {}).get('value_text_vocabulary')
            if vocabulary not in used or vocabulary not in held:
                if vocabulary:
                    result['warnings'] = sorted(set(result.get('warnings', [])) | {'unsupported_vocabulary'})
                continue
            parts = raw.split(spec['list_separator']) if 'list_separator' in spec else [raw]
            # Empty list != a token; empty scalar is a valid units/flag key.
            if 'list_separator' in spec and raw == '':
                continue
            for part in parts:
                if 'pair_separator' in spec:
                    pair = part.split(spec['pair_separator'], 1)
                    if len(pair) != 2:
                        continue
                    used[vocabulary].add(pair[0])
                    if spec['pair_vocabulary'] in used and spec['pair_vocabulary'] in held:
                        used[spec['pair_vocabulary']].add(pair[1])
                    else:
                        result['warnings'] = sorted(set(result.get('warnings', [])) | {'unsupported_vocabulary'})
                else:
                    used[vocabulary].add(part)
    result['sections'] = {section: {key: entry for key, entry in entries.items() if key in used[section]}
                          for section, entries in result['sections'].items()}
    result['coded_columns'] = columns
    return result


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DictionaryError('Duplicate descriptive dictionary field.')
        result[key] = value
    return result


def load_dictionary(directory):
    root = Path(directory).expanduser()
    if not root.is_absolute() or root.name != 'visible' or not root.is_dir() or any(p.is_symlink() for p in (root, *root.parents)):
        raise DictionaryError('Select a local visible directory without symlinks.')
    path = root / 'dictionary.json'
    if path.is_symlink():
        raise DictionaryError('The descriptive dictionary must not be a symlink.')
    if not path.exists():
        return validate_dictionary(None)
    try:
        if not path.is_file() or path.stat().st_size > MAX_DICTIONARY_BYTES:
            raise DictionaryError('Unsupported descriptive dictionary file.')
        content = path.read_bytes()
        if len(content) > MAX_DICTIONARY_BYTES:
            raise DictionaryError('Unsupported descriptive dictionary file.')
        value = json.loads(content.decode('utf-8'), object_pairs_hook=_unique_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(DictionaryError('Nonfinite descriptive dictionary value.')))
        # A source file never borrows an internal/legacy snapshot contract.
        # Unrecognized version shapes retain source rows with raw-key labels.
        return validate_dictionary(value, source_format=True)
    except DictionaryError:
        raise
    except (OSError, ValueError, UnicodeError, RecursionError, OverflowError):
        raise DictionaryError('Unable to read the descriptive dictionary safely.') from None
