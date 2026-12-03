"""Offline source-derived contracts, not execution of the upstream host."""
import json
import copy
import hashlib
import re
import stat
import unittest
from pathlib import Path

import torch

try:
    from host_contracts import host_matrix, host_tiers, replay_output, assert_custom_ui_preserved
    from test_host_compatibility_contracts import PackageImportContext
    from test_publish_candidate import _zip_bytes
except ModuleNotFoundError:
    from tests.host_contracts import host_matrix, host_tiers, replay_output, assert_custom_ui_preserved
    from tests.test_host_compatibility_contracts import PackageImportContext
    from tests.test_publish_candidate import _zip_bytes

from scripts import validate_publish_candidate as candidate

FIXTURES = Path(__file__).resolve().parent / 'fixtures'


def _fixture_sha256(payload: bytes) -> str:
    # IMPORTANT: Git may check out CRLF or LF; raw-byte hashes break Linux CI.
    # Normalize only CRLF, so whitespace, lone CR and content edits still fail.
    return hashlib.sha256(payload.replace(b'\r\n', b'\n')).hexdigest()


def _assert_source_contracts(matrix):
    tiers = {tier['id']: tier for tier in matrix['tiers']}
    for name, clauses in matrix['contracts']['source_contracts'].items():
        if not clauses:
            raise AssertionError(f'{name}: no source clause')
        for clause in clauses:
            if clause['side'] not in ('core', 'frontend') or not clause['tiers']:
                raise AssertionError(f'{name}: malformed clause')
            if not clause['needles'] or not all(isinstance(n, str) and n.strip() for n in clause['needles']):
                raise AssertionError(f'{name}: empty needle')
            for tier_id in clause['tiers']:
                if tier_id not in tiers:
                    raise AssertionError(f'{name}: unknown tier {tier_id}')
                if clause['path'] not in tiers[tier_id][clause['side']]['sources']:
                    raise AssertionError(f'{name}: {clause["path"]} not pinned on {tier_id}')


class CurrentHostContractsTests(unittest.TestCase):
    def test_fixture_digest_is_checkout_portable_but_detects_non_newline_edits(self):
        for name, digest in host_matrix()['historical_fixtures_sha256'].items():
            lf = (FIXTURES / name).read_bytes().replace(b'\r\n', b'\n')
            for variant in (lf, lf.replace(b'\n', b'\r\n')):
                with self.subTest(fixture=name, line_ending='CRLF' if b'\r\n' in variant else 'LF'):
                    self.assertEqual(digest['sha256'], _fixture_sha256(variant))
            for edited in (lf + b' ', lf.replace(b'\n', b'\r', 1), b'!' + lf[1:]):
                with self.subTest(fixture=name, mutation=edited[:20]):
                    self.assertNotEqual(_fixture_sha256(lf), _fixture_sha256(edited))

    def test_active_observations_distinguish_declared_and_independent_frontend(self):
        path = FIXTURES / 'host_compatibility_matrix_v2.json'
        self.assertTrue(path.exists(), 'active source matrix is missing; old current tiers cannot describe updated sources')
        matrix = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(
            ['desktop_floor', 'core_declared_frontend', 'independent_frontend_head'],
            [tier['id'] for tier in matrix['tiers']],
        )
        self.assertNotEqual(matrix['tiers'][1]['frontend']['commit'], matrix['tiers'][2]['frontend']['commit'])
        self.assertEqual(matrix['tiers'][1]['core']['declared_frontend_version'], matrix['tiers'][1]['frontend']['version'])
        self.assertFalse(matrix['host_execution_verified'])

    def test_source_identity_and_historical_fixture_integrity(self):
        matrix = host_matrix()
        self.assertEqual('source_derived_contract', matrix['evidence_kind'])
        self.assertEqual('sha256-crlf-to-lf', matrix['historical_fixtures_hash_format'])
        for tier in host_tiers():
            for source in (tier['core'], tier['frontend']):
                self.assertRegex(source['commit'], r'^[0-9a-f]{40}$')
                self.assertTrue(source['sources'])
                for path, pin in source['sources'].items():
                    self.assertEqual(source['commit'], pin['commit'])
                    self.assertRegex(pin['blob'], r'^[0-9a-f]{40}$')
                    self.assertTrue(pin['url'].endswith(f"/blob/{source['commit']}/{path}"))
                    self.assertTrue(pin['url'].startswith('https://github.com/Comfy-Org/'))
        self.assertEqual(16, matrix['tiers'][1]['core']['post_release_commits'])
        self.assertEqual(148, matrix['tiers'][2]['frontend']['post_release_commits'])
        self.assertNotIn('post_release_commits', matrix['tiers'][1]['frontend'])
        for name, digest in matrix['historical_fixtures_sha256'].items():
            with self.subTest(fixture=name):
                self.assertEqual(digest["sha256"], _fixture_sha256((FIXTURES / name).read_bytes()))
        text = json.dumps(matrix)
        self.assertIsNone(re.search(r'(?i)\.planning|reference/docs|[A-Z]:\\|/home/', text))

    def test_current_help_and_v1_decision_are_source_pinned(self):
        matrix = host_matrix()
        contract = matrix['contracts']
        self.assertEqual('DEFER_PRODUCTION', contract['decision'])
        self.assertFalse(contract['v0_0_2_stable'])
        self.assertEqual('V1_BEFORE_V3', contract['loader_precedence'])
        tiers = matrix['tiers']
        # Every tier pins the help service; the floor rules are a distinct source.
        help_blobs = [tier['frontend']['sources']['src/services/nodeHelpService.ts']['blob'] for tier in tiers]
        self.assertEqual(len(tiers), len(help_blobs))
        self.assertNotEqual(help_blobs[0], help_blobs[-1])
        shim_blobs = {tier['core']['sources']['comfy_api/v0_0_2/__init__.py']['blob'] for tier in tiers}
        self.assertEqual(1, len(shim_blobs))
        self.assertEqual('/extensions/{module}/docs/{node_id}/{locale}.md', contract['localized_lookup'])
        self.assertEqual('/extensions/{module}/docs/{node_id}.md', contract['fallback_lookup'])

    def test_superseded_observation_stays_byte_frozen(self):
        matrix = host_matrix()
        self.assertEqual({'fixture': 'host_compatibility_matrix_v1.json', 'observed_at': '2026-10-29'},
                         matrix['supersedes'])
        self.assertIn('host_compatibility_matrix_v1.json', matrix['historical_fixtures_sha256'])
        v1 = json.loads((FIXTURES / 'host_compatibility_matrix_v1.json').read_text(encoding='utf-8'))
        floor = {key: value for key, value in matrix['tiers'][0].items()
                 if key not in ('graph_model', 'execution_event_routing')}
        self.assertEqual(v1['tiers'][0], floor)
        self.assertEqual(v1['contracts'], {key: value for key, value in matrix['contracts'].items()
                                           if key != 'source_contracts'})

    def test_graph_model_and_routing_are_tier_specific(self):
        tiers = {tier['id']: tier for tier in host_tiers()}
        self.assertEqual(
            {'desktop_floor': ('single_root_reconfigure', 'displayed_graph'),
             'core_declared_frontend': ('single_root_reconfigure', 'displayed_graph'),
             'independent_frontend_head': ('per_workflow_root_graph', 'prompt_id_to_queued_workflow')},
            {key: (tier['graph_model'], tier['execution_event_routing']) for key, tier in tiers.items()},
        )
        presenter = 'src/platform/workflow/core/services/presentRootGraph.ts'
        for key, tier in tiers.items():
            with self.subTest(tier=key):
                per_workflow = tier['graph_model'] == 'per_workflow_root_graph'
                self.assertEqual(per_workflow, presenter in tier['frontend']['sources'])
        self.assertIn(presenter, tiers['core_declared_frontend']['frontend']['absent_sources'])
        self.assertNotIn('src/services/extensionService.ts', tiers['independent_frontend_head']['frontend']['sources'])

    def test_source_contracts_are_tied_to_pinned_paths(self):
        matrix = host_matrix()
        _assert_source_contracts(matrix)
        self.assertEqual(
            {'custom_event_dispatch', 'execution_id_form', 'module_shim_emission',
             'per_workflow_root_graph', 'prompt_hook_before_client_id',
             'prompt_id_workflow_routing', 'widget_identity', 'workflow_identity'},
            set(matrix['contracts']['source_contracts']),
        )
        order = matrix['contracts']['source_contracts']['prompt_hook_before_client_id'][0]['needles']
        self.assertIn('trigger_on_prompt', order[0])
        self.assertIn('client_id', order[1])
        # Mutation controls: an unpinned path, an unknown tier or an empty needle must fail.
        mutations = [
            lambda m: m['tiers'][1]['frontend']['sources'].pop('packages/api-client/src/ComfyApi.ts'),
            lambda m: m['contracts']['source_contracts']['per_workflow_root_graph'][0]['tiers'].append('core_declared_frontend'),
            lambda m: m['contracts']['source_contracts']['workflow_identity'][0].update(tiers=['no_such_tier']),
            lambda m: m['contracts']['source_contracts']['widget_identity'][0].update(needles=['']),
            lambda m: m['contracts']['source_contracts']['execution_id_form'][0].update(side='desktop'),
        ]
        for index, mutate in enumerate(mutations):
            broken = copy.deepcopy(matrix)
            mutate(broken)
            with self.subTest(mutation=index), self.assertRaises(AssertionError):
                _assert_source_contracts(broken)

    def test_real_product_outputs_survive_additive_fresh_and_cache_contract(self):
        with PackageImportContext() as package:
            saver = package.NODE_CLASS_MAPPINGS['AdvancedImageSaver']()
            mask = package.NODE_CLASS_MAPPINGS['TP_SaveMask']()
            resolution = package.NODE_CLASS_MAPPINGS['TP_AdvancedResolutionSelector']()
            saved = saver.save_images(torch.zeros((1, 2, 2, 3)), output_path='.', metadata_mode='none', embed_workflow='false')
            masked = mask.save_mask(torch.zeros((1, 2, 2)))
            resolved = resolution.select_resolution('fixed', '16:9', 'landscape', 1, 1, 1.0, 8, 0)
            root = Path(saver.output_dir)
            for product in (saved, masked):
                ui = {**product['ui'], **resolved['ui']}
                frozen = copy.deepcopy(ui)
                for assets in (False, True):
                    for cached in (False, True):
                        with self.subTest(assets=assets, cached=cached):
                            result = replay_output(ui, root, assets_enabled=assets, cached=cached)
                            assert_custom_ui_preserved(ui, result)
                            self.assertEqual(ui['images'][0]['filename'], result['images'][0]['filename'])
                            self.assertEqual(assets, 'id' in result['images'][0])
                self.assertEqual(frozen, ui)
                broken = copy.deepcopy(ui)
                broken.pop('tp_advanced_resolution')
                with self.assertRaisesRegex(AssertionError, 'custom UI lost'):
                    assert_custom_ui_preserved(ui, broken)
                for field, value in [('filename', '../outside.png'), ('type', 'unknown'), ('subfolder', '../')]:
                    broken = copy.deepcopy(ui)
                    broken['images'][0][field] = value
                    with self.assertRaises(AssertionError):
                        replay_output(broken, root, assets_enabled=True)
                broken = copy.deepcopy(ui)
                broken['images'][0].pop('filename')
                with self.assertRaisesRegex(AssertionError, 'missing legacy'):
                    replay_output(broken, root, assets_enabled=False)
                enriched = replay_output(ui, root, assets_enabled=True)
                stale = copy.deepcopy(enriched)
                stale['images'][0].update(id='stale', preview_id='stale')
                replayed = replay_output(stale, root, assets_enabled=False, cached=True)
                self.assertNotIn('id', replayed['images'][0])
                self.assertNotIn('preview_id', replayed['images'][0])

    def test_archive_negative_controls_for_internal_and_bytecode_members(self):
        expected = [candidate.TrackedPath('module.py', candidate.REGULAR_FILE_MODE)]
        entry = ('module.py', b'# public module\n', stat.S_IFREG | 0o644)
        self.assertEqual(1, candidate.verify_archive_bytes(_zip_bytes([entry]), expected).member_count)
        for name in ('.planning/notes.md', 'reference/host.py', '__pycache__/module.pyc', 'prototype.py'):
            with self.subTest(name=name), self.assertRaises(candidate.CandidateError):
                candidate.verify_archive_bytes(_zip_bytes([entry, (name, b'x', stat.S_IFREG | 0o644)]), expected)
