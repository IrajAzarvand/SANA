import * as THREE from 'three';
import {
  getDeviceMarkerRotation,
  getDeviceMarkerScale,
  getNextInstanceCapacity,
} from './deviceMarker3DMath.js';

const INITIAL_INSTANCE_CAPACITY = 32;
const WORLD_UP = new THREE.Vector3(0, 0, 1);
const HEADING_QUATERNION = new THREE.Quaternion();
const dummy = new THREE.Object3D();

// Match the silhouette of the existing 2D OpenStreetMap marker, then extrude
// it with a white rim and raised blue face. No car model or replacement symbol.
function createDeviceMarkerGeometry() {
  const shape = new THREE.Shape();
  shape.moveTo(0, -0.9);
  shape.lineTo(0.65, 0.75);
  shape.lineTo(0, 0.4);
  shape.lineTo(-0.65, 0.75);
  shape.closePath();
  const geometry = new THREE.ExtrudeGeometry(shape, {
    depth: 0.14,
    bevelEnabled: true,
    bevelSegments: 4,
    steps: 1,
    bevelSize: 0.055,
    bevelThickness: 0.045,
    curveSegments: 8,
  });
  geometry.computeVertexNormals();
  geometry.computeBoundingSphere();
  return geometry;
}

function createInstancedMesh(geometry, material, capacity = INITIAL_INSTANCE_CAPACITY) {
  const mesh = new THREE.InstancedMesh(geometry, material, capacity);
  mesh.count = 0;
  mesh.frustumCulled = false;
  mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
  return mesh;
}

function ensureInstanceCapacity(scene, meshes, index, requiredCount) {
  const current = meshes[index];
  if (requiredCount <= current.instanceMatrix.count) return current;
  const capacity = getNextInstanceCapacity(current.instanceMatrix.count, requiredCount);
  const replacement = createInstancedMesh(current.geometry, current.material, capacity);
  scene.remove(current);
  current.dispose?.();
  scene.add(replacement);
  meshes[index] = replacement;
  return replacement;
}

export function createDeviceMarker3DLayer(maplibre) {
  let map = null;
  let renderer = null;
  let camera = null;
  let scene = null;
  let markerMeshes = [];
  let positions = [];
  let lastRenderStatus = '';

  const layer = {
    id: 'sana-live-device-marker-3d',
    type: 'custom',
    renderingMode: '3d',

    onAdd(mapInstance, gl) {
      map = mapInstance;
      camera = new THREE.Camera();
      scene = new THREE.Scene();
      scene.add(new THREE.HemisphereLight(0xf2f8ff, 0x26384d, 1.7));
      const keyLight = new THREE.DirectionalLight(0xffffff, 2.5);
      keyLight.position.set(-3, -4, 8);
      scene.add(keyLight);
      const fillLight = new THREE.DirectionalLight(0x8bd5ff, 0.75);
      fillLight.position.set(4, 2, 5);
      scene.add(fillLight);

      renderer = new THREE.WebGLRenderer({
        canvas: map.getCanvas(),
        context: gl,
        antialias: true,
      });
      renderer.autoClear = false;
      renderer.outputColorSpace = THREE.SRGBColorSpace;
      renderer.toneMapping = THREE.NoToneMapping;

      const geometry = createDeviceMarkerGeometry();
      const outlineMaterial = new THREE.MeshStandardMaterial({
        color: 0xffffff,
        metalness: 0.18,
        roughness: 0.25,
      });
      // Deliberately independent of device status: every marker has one color.
      const faceMaterial = new THREE.MeshStandardMaterial({
        color: 0x1687d9,
        metalness: 0.42,
        roughness: 0.23,
      });
      markerMeshes = [
        createInstancedMesh(geometry, outlineMaterial),
        createInstancedMesh(geometry, faceMaterial),
      ];
      markerMeshes.forEach((mesh) => scene.add(mesh));
      layer.onMarkerReady?.();
      map.triggerRepaint();
    },

    setPositions(nextPositions) {
      positions = nextPositions.filter((position) => (
        Number.isFinite(Number(position.latitude))
        && Number.isFinite(Number(position.longitude))
      ));
      if (map) map.triggerRepaint();
    },

    render(_gl, args) {
      if (!renderer || !camera || !map || !scene || markerMeshes.length !== 2) return;
      const mapCenter = maplibre.MercatorCoordinate.fromLngLat(map.getCenter(), 0);
      const projection = args.defaultProjectionData.mainMatrix;
      camera.projectionMatrix.fromArray(projection);
      const matrix = camera.projectionMatrix.elements;
      matrix[12] = projection[0] * mapCenter.x + projection[4] * mapCenter.y + projection[8] * mapCenter.z + projection[12];
      matrix[13] = projection[1] * mapCenter.x + projection[5] * mapCenter.y + projection[9] * mapCenter.z + projection[13];
      matrix[14] = projection[2] * mapCenter.x + projection[6] * mapCenter.y + projection[10] * mapCenter.z + projection[14];
      matrix[15] = projection[3] * mapCenter.x + projection[7] * mapCenter.y + projection[11] * mapCenter.z + projection[15];
      camera.projectionMatrixInverse.copy(camera.projectionMatrix).invert();

      const zoom = map.getZoom();
      const [outlineMesh, faceMesh] = markerMeshes;
      if (zoom < 10) {
        outlineMesh.count = 0;
        faceMesh.count = 0;
        if (lastRenderStatus !== '0:false') {
          lastRenderStatus = '0:false';
          layer.onRenderStatus?.({ instanceCount: 0, rendered: false });
        }
        return;
      }

      const markerScale = getDeviceMarkerScale(zoom, 1.64, 38);
      const transforms = positions.map((position) => {
        const point = maplibre.MercatorCoordinate.fromLngLat(
          [Number(position.longitude), Number(position.latitude)], 0,
        );
        let relativeX = point.x - mapCenter.x;
        if (relativeX > 0.5) relativeX -= 1;
        if (relativeX < -0.5) relativeX += 1;
        HEADING_QUATERNION.setFromAxisAngle(WORLD_UP, getDeviceMarkerRotation(position.heading));
        return {
          x: relativeX,
          y: point.y - mapCenter.y,
          z: point.z - mapCenter.z,
          rotation: HEADING_QUATERNION.clone(),
        };
      });

      markerMeshes = markerMeshes.map((mesh, index) => ensureInstanceCapacity(scene, markerMeshes, index, positions.length));
      const [activeOutlineMesh, activeFaceMesh] = markerMeshes;
      activeOutlineMesh.count = positions.length;
      activeFaceMesh.count = positions.length;

      transforms.forEach(({ x, y, z, rotation }, index) => {
        dummy.position.set(x, y, z + markerScale * 0.035);
        dummy.quaternion.copy(rotation);
        dummy.scale.setScalar(markerScale);
        dummy.updateMatrix();
        activeOutlineMesh.setMatrixAt(index, dummy.matrix);

        dummy.position.set(x, y, z + markerScale * 0.055);
        dummy.quaternion.copy(rotation);
        dummy.scale.set(markerScale * 0.88, markerScale * 0.88, markerScale * 0.82);
        dummy.updateMatrix();
        activeFaceMesh.setMatrixAt(index, dummy.matrix);
      });
      activeOutlineMesh.instanceMatrix.needsUpdate = true;
      activeFaceMesh.instanceMatrix.needsUpdate = true;

      renderer.resetState();
      const canvas = map.getCanvas();
      renderer.setViewport(0, 0, canvas.width, canvas.height);
      renderer.render(scene, camera);
      const instanceCount = activeFaceMesh.count;
      const rendered = instanceCount > 0 && renderer.info.render.calls > 0;
      const renderStatus = String(instanceCount) + ':' + String(rendered);
      if (renderStatus !== lastRenderStatus) {
        lastRenderStatus = renderStatus;
        layer.onRenderStatus?.({ instanceCount, rendered });
      }
    },

    onRemove() {
      markerMeshes.forEach((mesh) => mesh.dispose?.());
      if (scene) {
        scene.traverse((object) => {
          if (!object.isMesh) return;
          object.geometry?.dispose();
          if (Array.isArray(object.material)) object.material.forEach((material) => material.dispose());
          else object.material?.dispose();
        });
      }
      markerMeshes = [];
      scene = null;
      renderer?.dispose();
      renderer = null;
      camera = null;
      map = null;
      positions = [];
    },
  };
  return layer;
}
