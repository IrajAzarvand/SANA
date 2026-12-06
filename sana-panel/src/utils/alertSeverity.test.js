import test from 'node:test';
import assert from 'node:assert/strict';
import { resolveGpsAlertSeverity } from './alertSeverity.js';

test('classifies emergency and safety alarms as critical', () => {
  for (const alarm of ['sos', 'accident', 'fallDown', 'fuelLeak', 'tampering', 'removing', 'powerOff']) {
    assert.equal(resolveGpsAlertSeverity({ type: 'alarm', attributes: { alarm } }), 'critical', alarm);
  }
});

test('classifies battery and electrical warnings below critical', () => {
  for (const alarm of ['lowBattery', 'lowPower', 'low_voltage', 'fault', 'gpsAntennaCut']) {
    assert.equal(resolveGpsAlertSeverity({ type: 'alarm', attributes: { alarm } }), 'warning', alarm);
  }
});

test('uses the highest severity when an event contains multiple alarm codes', () => {
  assert.equal(resolveGpsAlertSeverity({ type: 'alarm', attributes: { alarm: 'lowBattery,sos' } }), 'critical');
  assert.equal(resolveGpsAlertSeverity({ type: 'alarm', attributes: { alarm: ['lowBattery', 'powerOn'] } }), 'warning');
});

test('unknown or missing alarm codes are warnings, not critical alerts', () => {
  assert.equal(resolveGpsAlertSeverity({ type: 'alarm', attributes: { alarm: 'vendorSpecificCode' } }), 'warning');
  assert.equal(resolveGpsAlertSeverity({ type: 'alarm', attributes: {} }), 'warning');
});

test('does not override severity for non-alarm Traccar event types', () => {
  assert.equal(resolveGpsAlertSeverity({ type: 'deviceOffline' }, 'warning'), 'warning');
  assert.equal(resolveGpsAlertSeverity({ type: 'deviceOnline' }, 'info'), 'info');
});
