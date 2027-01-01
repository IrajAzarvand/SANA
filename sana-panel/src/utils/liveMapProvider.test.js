import test from 'node:test';
import assert from 'node:assert/strict';
import { resolveLiveMapProvider } from './liveMapProvider.js';

test('site admins can use OSM or Neshan, with unsupported providers falling back to OSM', () => {
  assert.equal(resolveLiveMapProvider('leaflet-osm', true), 'leaflet-osm');
  assert.equal(resolveLiveMapProvider('neshan-leaflet', true), 'neshan-leaflet');
  assert.equal(resolveLiveMapProvider('openfreemap-leaflet', true), 'leaflet-osm');
  assert.equal(resolveLiveMapProvider('unknown-provider', true), 'leaflet-osm');
});

test('all non-admin roles are kept on OpenStreetMap', () => {
  for (const role of ['main_user', 'branch_manager', 'personal_user']) {
    assert.equal(resolveLiveMapProvider('neshan-leaflet', false), 'leaflet-osm', role);
    assert.equal(resolveLiveMapProvider('leaflet-osm', false), 'leaflet-osm', role);
    assert.equal(resolveLiveMapProvider('openfreemap-leaflet', false), 'leaflet-osm', role);
  }
});
