import * as THREE from 'three';
import { getNextInstanceCapacity } from './vehicle3DMath.js';

const STATUS_COLORS = {
  moving: '#14b8a6',
  stopped: '#f59e0b',
  offline: '#64748b',
  unknown: '#94a3b8',
};

function loftGeometry(rings, segments = 32) {
  const vertices = [];
  const indices = [];
  rings.forEach(([y, width, centerZ, height], ringIndex) => {
    for (let step = 0; step <= segments; step += 1) {
      const angle = (step / segments) * Math.PI * 2;
      vertices.push(
        Math.cos(angle) * width,
        y,
        centerZ + Math.sin(angle) * height,
      );
      if (ringIndex > 0 && step > 0) {
        const current = ringIndex * (segments + 1) + step;
        const previous = current - (segments + 1);
        indices.push(previous - 1, current - 1, current, previous - 1, current, previous);
      }
    }
  });
  const firstCenter = vertices.length / 3;
  vertices.push(0, rings[0][0], rings[0][2]);
  const lastRingOffset = (rings.length - 1) * (segments + 1);
  const lastCenter = vertices.length / 3;
  vertices.push(0, rings[rings.length - 1][0], rings[rings.length - 1][2]);
  for (let step = 0; step < segments; step += 1) {
    indices.push(firstCenter, step, step + 1);
    indices.push(lastCenter, lastRingOffset + step + 1, lastRingOffset + step);
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3));
  geometry.setIndex(indices);
  geometry.computeVertexNormals();
  return geometry;
}

function makeWindowGeometry() {
  const vertices = [
    // Front windscreen
    -0.43, 0.94, 1.12, 0.43, 0.94, 1.12, 0.34, 0.63, 1.34,
    -0.43, 0.94, 1.12, 0.34, 0.63, 1.34, -0.34, 0.63, 1.34,
    // Rear windscreen
    -0.36, -1.02, 1.31, 0.36, -1.02, 1.31, 0.43, -1.28, 1.12,
    -0.36, -1.02, 1.31, 0.43, -1.28, 1.12, -0.43, -1.28, 1.12,
    // Left and right side glass
    -0.545, -0.94, 1.12, -0.545, 0.55, 1.12, -0.545, 0.37, 1.31,
    -0.545, -0.94, 1.12, -0.545, 0.37, 1.31, -0.545, -0.83, 1.31,
    0.545, -0.94, 1.12, 0.545, 0.55, 1.12, 0.545, 0.37, 1.31,
    0.545, -0.94, 1.12, 0.545, 0.37, 1.31, 0.545, -0.83, 1.31,
  ];
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3));
  geometry.computeVertexNormals();
  return geometry;
}

function createParts() {
  const silver = new THREE.MeshPhysicalMaterial({
    color: '#bfc8d0', metalness: 0.38, roughness: 0.27, side: THREE.DoubleSide,
    clearcoat: 0.95, clearcoatRoughness: 0.14,
  });
  const brightSilver = new THREE.MeshPhysicalMaterial({
    color: '#e5ebef', metalness: 0.28, roughness: 0.22, clearcoat: 1, side: THREE.DoubleSide,
  });
  const glass = new THREE.MeshPhysicalMaterial({
    color: '#142b3c', metalness: 0.12, roughness: 0.16,
    clearcoat: 1, clearcoatRoughness: 0.08, side: THREE.DoubleSide,
  });
  const tire = new THREE.MeshStandardMaterial({ color: '#171d24', roughness: 0.82 });
  const rim = new THREE.MeshStandardMaterial({ color: '#aeb8c2', metalness: 0.58, roughness: 0.24 });
  const headlamp = new THREE.MeshStandardMaterial({
    color: '#fff3d4', emissive: '#b5a477', emissiveIntensity: 0.35, metalness: 0.2,
  });
  const tailLamp = new THREE.MeshStandardMaterial({
    color: '#c62936', emissive: '#8f111b', emissiveIntensity: 0.35,
  });
  const shadowCanvas = document.createElement('canvas');
  shadowCanvas.width = 128;
  shadowCanvas.height = 128;
  const shadowContext = shadowCanvas.getContext('2d');
  const shadowGradient = shadowContext.createRadialGradient(64, 64, 5, 64, 64, 64);
  shadowGradient.addColorStop(0, 'rgba(9,15,24,0.38)');
  shadowGradient.addColorStop(0.55, 'rgba(9,15,24,0.16)');
  shadowGradient.addColorStop(1, 'rgba(9,15,24,0)');
  shadowContext.fillStyle = shadowGradient;
  shadowContext.fillRect(0, 0, 128, 128);
  const shadowTexture = new THREE.CanvasTexture(shadowCanvas);
  shadowTexture.colorSpace = THREE.SRGBColorSpace;
  const shadow = new THREE.MeshBasicMaterial({
    map: shadowTexture, transparent: true, opacity: 0.9, depthWrite: false,
    side: THREE.DoubleSide,
  });
  const halo = new THREE.MeshBasicMaterial({ color: '#ffffff', transparent: true, opacity: 0.95, depthWrite: false });

  const body = loftGeometry([
    [-2.18, 0.43, 0.55, 0.28], [-1.94, 0.68, 0.61, 0.37],
    [-1.55, 0.82, 0.65, 0.43], [-0.75, 0.88, 0.66, 0.44],
    [0.72, 0.86, 0.66, 0.43], [1.55, 0.78, 0.63, 0.4],
    [1.98, 0.62, 0.58, 0.33], [2.16, 0.4, 0.54, 0.26],
  ], 40);
  const cabin = loftGeometry([
    [-1.34, 0.43, 0.91, 0.2], [-1.12, 0.53, 1.02, 0.34],
    [-0.72, 0.55, 1.06, 0.37], [0.58, 0.54, 1.06, 0.37],
    [0.98, 0.45, 0.98, 0.29], [1.14, 0.34, 0.89, 0.18],
  ], 32);
  const roofShape = new THREE.Shape();
  roofShape.moveTo(-0.34, -0.9);
  roofShape.quadraticCurveTo(-0.43, -0.9, -0.43, -0.72);
  roofShape.lineTo(-0.36, 0.58);
  roofShape.quadraticCurveTo(-0.34, 0.79, -0.16, 0.82);
  roofShape.lineTo(0.16, 0.82);
  roofShape.quadraticCurveTo(0.34, 0.79, 0.36, 0.58);
  roofShape.lineTo(0.43, -0.72);
  roofShape.quadraticCurveTo(0.43, -0.9, 0.34, -0.9);
  roofShape.closePath();
  const roof = new THREE.ShapeGeometry(roofShape, 12);
  roof.translate(0, -0.05, 1.435);

  const wheels = new THREE.CylinderGeometry(0.36, 0.36, 0.23, 28, 1);
  wheels.rotateZ(Math.PI / 2);
  const hubs = new THREE.CylinderGeometry(0.205, 0.205, 0.238, 24, 1);
  hubs.rotateZ(Math.PI / 2);
  const bumper = new THREE.BoxGeometry(1.05, 0.12, 0.12);
  const lamp = new THREE.BoxGeometry(0.24, 0.08, 0.055);
  const mirror = new THREE.SphereGeometry(0.12, 16, 10);
  const shadowGeometry = new THREE.CircleGeometry(1, 48);
  shadowGeometry.scale(0.98, 2.28, 1);
  const haloGeometry = new THREE.RingGeometry(2.25, 2.34, 64);

  return [
    { key: 'shadow', geometry: shadowGeometry, material: shadow, position: [0, 0, 0.025] },
    { key: 'body', geometry: body, material: silver, position: [0, 0, 0] },
    { key: 'cabin', geometry: cabin, material: brightSilver, position: [0, 0, 0] },
    { key: 'roof-glass', geometry: roof, material: glass, position: [0, 0, 0] },
    { key: 'windows', geometry: makeWindowGeometry(), material: glass, position: [0, 0, 0] },
    ...[-1, 1].flatMap((side) => [-1.22, 1.2].map((along) => ({
      key: `wheel-${side}-${along}`, geometry: wheels, material: tire,
      position: [side * 0.82, along, 0.39],
    }))),
    ...[-1, 1].flatMap((side) => [-1.22, 1.2].map((along) => ({
      key: `hub-${side}-${along}`, geometry: hubs, material: rim,
      position: [side * 0.82, along, 0.39],
    }))),
    { key: 'front-bumper', geometry: bumper, material: brightSilver, position: [0, 2.08, 0.48] },
    { key: 'rear-bumper', geometry: bumper, material: brightSilver, position: [0, -2.08, 0.48] },
    ...[-1, 1].flatMap((side) => [
      { key: `headlamp-${side}`, geometry: lamp, material: headlamp, position: [side * 0.48, 2.02, 0.79] },
      { key: `taillamp-${side}`, geometry: lamp, material: tailLamp, position: [side * 0.48, -2.02, 0.72] },
      { key: `mirror-${side}`, geometry: mirror, material: silver, position: [side * 0.63, 0.73, 0.91] },
    ]),
    { key: 'status-halo', geometry: haloGeometry, material: halo, position: [0, 0, 0.04] },
  ];
}

export function createVehicle3DLayer(maplibre) {
  let map = null;
  let renderer = null;
  let camera = null;
  let parts = [];
  let positions = [];
  const dummy = new THREE.Object3D();
  const statusColor = new THREE.Color();

  const layer = {
    id: 'sana-live-vehicle-3d',
    type: 'custom',
    renderingMode: '3d',

    onAdd(mapInstance, gl) {
      map = mapInstance;
      camera = new THREE.Camera();
      const ambient = new THREE.AmbientLight(0xffffff, 1.65);
      const keyLight = new THREE.DirectionalLight(0xffffff, 2.2);
      keyLight.position.set(-4, 5, 9);
      const fillLight = new THREE.DirectionalLight(0xb9d8ff, 0.75);
      fillLight.position.set(5, -3, 5);
      const rimLight = new THREE.DirectionalLight(0xffffff, 1.0);
      rimLight.position.set(0, -5, 7);
      const scene = new THREE.Scene();
      scene.add(ambient, keyLight, fillLight, rimLight);
      parts = createParts().map((part) => {
        const mesh = new THREE.InstancedMesh(part.geometry, part.material, 32);
        mesh.count = 0;
        mesh.frustumCulled = false;
        mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
        mesh.userData = part;
        scene.add(mesh);
        return mesh;
      });
      layer.scene = scene;
      renderer = new THREE.WebGLRenderer({
        canvas: map.getCanvas(),
        context: gl,
        antialias: true,
      });
      renderer.autoClear = false;
      renderer.outputColorSpace = THREE.SRGBColorSpace;
      renderer.toneMapping = THREE.ACESFilmicToneMapping;
      renderer.toneMappingExposure = 1.12;
    },

    setPositions(nextPositions) {
      positions = nextPositions.filter((position) => (
        Number.isFinite(Number(position.latitude))
        && Number.isFinite(Number(position.longitude))
      ));
      if (map) map.triggerRepaint();
    },

    render(_gl, args) {
      if (!renderer || !camera || !map) return;
      const mapCenter = maplibre.MercatorCoordinate.fromLngLat(map.getCenter(), 0);
      const projection = args.defaultProjectionData.mainMatrix;
      camera.projectionMatrix.fromArray(projection);
      const matrix = camera.projectionMatrix.elements;
      // Compose the local world origin in JS double precision before Float32 upload.
      matrix[12] = projection[0] * mapCenter.x + projection[4] * mapCenter.y
        + projection[8] * mapCenter.z + projection[12];
      matrix[13] = projection[1] * mapCenter.x + projection[5] * mapCenter.y
        + projection[9] * mapCenter.z + projection[13];
      matrix[14] = projection[2] * mapCenter.x + projection[6] * mapCenter.y
        + projection[10] * mapCenter.z + projection[14];
      matrix[15] = projection[3] * mapCenter.x + projection[7] * mapCenter.y
        + projection[11] * mapCenter.z + projection[15];
      camera.projectionMatrixInverse.copy(camera.projectionMatrix).invert();
      const zoom = map.getZoom();
      if (zoom < 10) {
        parts.forEach((mesh) => { mesh.count = 0; });
        return;
      }
      const worldUnitsPerPixel = 1 / (512 * (2 ** zoom));
      const scale = (42 * worldUnitsPerPixel) / 4.36;
      const transforms = positions.map((position) => {
        const point = maplibre.MercatorCoordinate.fromLngLat(
          [Number(position.longitude), Number(position.latitude)],
          0,
        );
        let relativeX = point.x - mapCenter.x;
        if (relativeX > 0.5) relativeX -= 1;
        if (relativeX < -0.5) relativeX += 1;
        const heading = ((Number(position.heading) || 0) * Math.PI / 180);
        return {
          x: relativeX,
          y: point.y - mapCenter.y,
          z: point.z - mapCenter.z,
          heading,
          cosHeading: Math.cos(heading),
          sinHeading: Math.sin(heading),
        };
      });

      parts.forEach((mesh, index) => {
        if (positions.length > mesh.instanceMatrix.count) {
          const replacement = new THREE.InstancedMesh(
            mesh.geometry,
            mesh.material,
            getNextInstanceCapacity(mesh.instanceMatrix.count, positions.length),
          );
          replacement.count = 0;
          replacement.frustumCulled = false;
          replacement.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
          replacement.userData = mesh.userData;
          layer.scene.remove(mesh);
          mesh.dispose();
          layer.scene.add(replacement);
          parts[index] = replacement;
          mesh = replacement;
        }
        const { key, position: offset = [0, 0, 0] } = mesh.userData;
        mesh.count = positions.length;
        positions.forEach((position, index) => {
          const { x, y, z, heading, cosHeading, sinHeading } = transforms[index];
          dummy.position.set(
            x,
            y,
            z + offset[2] * scale,
          );
          dummy.rotation.set(0, 0, Math.PI + heading);
          dummy.scale.set(scale, scale, scale);
          if (key !== 'shadow' && key !== 'status-halo') {
            dummy.position.x += (-offset[0] * scale) * cosHeading
              + (offset[1] * scale) * sinHeading;
            dummy.position.y += (-offset[0] * scale) * sinHeading
              - (offset[1] * scale) * cosHeading;
          }
          dummy.updateMatrix();
          mesh.setMatrixAt(index, dummy.matrix);
          if (key === 'status-halo') {
            statusColor.set(STATUS_COLORS[position.status] || STATUS_COLORS.unknown);
            mesh.setColorAt(index, statusColor);
          }
        });
        mesh.instanceMatrix.needsUpdate = true;
        if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
      });

      renderer.resetState();
      const canvas = map.getCanvas();
      renderer.setViewport(0, 0, canvas.width, canvas.height);
      renderer.render(layer.scene, camera);
    },

    onRemove() {
      new Set(parts.map((mesh) => mesh.geometry)).forEach((geometry) => geometry.dispose());
      new Set(parts.map((mesh) => mesh.material)).forEach((material) => {
        material.map?.dispose();
        material.dispose();
      });
      parts = [];
      layer.scene = null;
      renderer?.dispose();
      renderer = null;
      camera = null;
      map = null;
      positions = [];
    },
  };

  return layer;
}
