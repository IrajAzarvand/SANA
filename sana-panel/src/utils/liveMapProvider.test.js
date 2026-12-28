import test from 'node:test';
import assert from 'node:assert/strict';
import { resolveLiveMapProvider } from './liveMapProvider.js';

test('site admins can use the configured map provider', () => {
  assert.equal(resolveLiveMapProvider('openfreemap-leaflet', true), 'openfreemap-leaflet');
  assert.equal(resolveLiveMapProvider('leaflet-osm', true), 'leaflet-osm');
  assert.equal(resolveLiveMapProvider('neshan-leaflet', true), 'neshan-leaflet');
});

test('all non-admin roles are kept on OpenStreetMap regardless of the global setting', () => {
  for (const role of ['main_user', 'branch_manager', 'personal_user']) {
    assert.equal(resolveLiveMapProvider('openfreemap-leaflet', false), 'leaflet-osm', role);
    assert.equal(resolveLiveMapProvider('neshan-leaflet', false), 'leaflet-osm', role);
    assert.equal(resolveLiveMapProvider('leaflet-osm', false), 'leaflet-osm', role);
  }
});
