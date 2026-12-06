// Alarm codes mirror Traccar Position alarm constants; unknown vendor codes remain warnings.
import test from 'node:test';
import assert from 'node:assert/strict';
import { resolveGpsAlertSeverity } from './alertSeverity.js';

test('classifies emergency and direct safety alarms as critical', () => {
  for (const alarm of ['sos', 'accident', 'fallDown', 'fuelLeak', 'tampering', 'removing', 'fatigueDriving']) {
    assert.equal(resolveGpsAlertSeverity({ type: 'alarm', attributes: { alarm } }), 'critical', alarm);
  }
});

test('classifies power, battery, device and vehicle-condition alarms as warnings', () => {
  for (const alarm of [
    'general', 'vibration', 'movement', 'overspeed', 'lowSpeed', 'lowPower', 'lowBattery',
    'fault', 'door', 'geofence', 'geofenceEnter', 'geofenceExit', 'gpsAntennaCut', 'tow',
    'idle', 'highRpm', 'hardAcceleration', 'hardBraking', 'hardCornering', 'laneChange',
    'powerOff', 'powerCut', 'temperature', 'parking', 'bonnet', 'footBrake', 'jamming',
  ]) {
    assert.equal(resolveGpsAlertSeverity({ type: 'alarm', attributes: { alarm } }), 'warning', alarm);
  }
});

test('classifies restored or informational states as info', () => {
  for (const alarm of ['powerOn', 'powerRestored', 'lock', 'unlock']) {
    assert.equal(resolveGpsAlertSeverity({ type: 'alarm', attributes: { alarm } }), 'info', alarm);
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
