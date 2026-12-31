import * as THREE from 'three';
import {
  getDirectionalArrowRotation,
  getDirectionalArrowScale,
  getNextInstanceCapacity,
} from './vehicle3DMath.js';

const INITIAL_INSTANCE_CAPACITY = 32;
const WORLD_UP = new THREE.Vector3(0, 0, 1);
const HEADING_QUATERNION = new THREE.Quaternion();
const dummy = new THREE.Object3D();

function createArrowGeometry() {
  // A beveled extrusion: real side walls and a raised top face, not a flat icon.
  const shape = new THREE.Shape();
  shape.moveTo(0, -0.82);
  shape.lineTo(-0.39, -0.22);
  shape.lineTo(-0.17, -0.22);
  shape.lineTo(-0.17, 0.62);
  shape.lineTo(0.17, 0.62);
  shape.lineTo(0.17, -0.22);
  shape.lineTo(0.39, -0.22);
  shape.closePath();
  const geometry = new THREE.ExtrudeGeometry(shape, {
    depth: 0.16,
    bevelEnabled: true,
    bevelSegments: 3,
    steps: 1,
    bevelSize: 0.035,
    bevelThickness: 0.035,
    curveSegments: 8,
  });
  geometry.computeVertexNormals();
  geometry.computeBoundingSphere();
  return geometry;
}

function createBaseGeometry() {
  const geometry = new THREE.CylinderGeometry(0.245, 0.245, 0.095, 32);
  geometry.rotateX(Math.PI / 2);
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

export function createVehicle3DLayer(maplibre) {
  let map = null;
  let renderer = null;
  let camera = null;
  let scene = null;
  let markerMeshes = [];
  let positions = [];
  let lastRenderStatus = '';

  const layer = {
    id: 'sana-live-directional-arrow-3d',
    type: 'custom',
    renderingMode: '3d',

    onAdd(mapInstance, gl) {
      map = mapInstance;
      camera = new THREE.Camera();
      scene = new THREE.Scene();
      scene.add(new THREE.HemisphereLight(0xeaf4ff, 0x24364d, 1.65));

      const keyLight = new THREE.DirectionalLight(0xffffff, 2.4);
      keyLight.position.set(-3, -4, 8);
      scene.add(keyLight);
      const fillLight = new THREE.DirectionalLight(0x75c9ff, 0.8);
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

      const arrowGeometry = createArrowGeometry();
      const baseGeometry = createBaseGeometry();
      const arrowMaterials = [
        new THREE.MeshStandardMaterial({
          color: 0x12365c,
          metalness: 0.72,
          roughness: 0.28,
        }),
        new THREE.MeshStandardMaterial({
          color: 0x31b8f2,
          metalness: 0.48,
          roughness: 0.24,
        }),
      ];
      const baseMaterial = new THREE.MeshStandardMaterial({
        color: 0x0b1e33,
        metalness: 0.68,
        roughness: 0.3,
      });
      markerMeshes = [
        createInstancedMesh(arrowGeometry, arrowMaterials),
        createInstancedMesh(baseGeometry, baseMaterial),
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
      const [arrowMesh, baseMesh] = markerMeshes;
      if (zoom < 10) {
        arrowMesh.count = 0;
        baseMesh.count = 0;
        if (lastRenderStatus !== '0:false') {
          lastRenderStatus = '0:false';
          layer.onRenderStatus?.({ instanceCount: 0, rendered: false });
        }
        return;
      }

      const markerScale = getDirectionalArrowScale(zoom, 1.64, 38);
      const transforms = positions.map((position) => {
        const point = maplibre.MercatorCoordinate.fromLngLat(
          [Number(position.longitude), Number(position.latitude)],
          0,
        );
        let relativeX = point.x - mapCenter.x;
        if (relativeX > 0.5) relativeX -= 1;
        if (relativeX < -0.5) relativeX += 1;
        HEADING_QUATERNION.setFromAxisAngle(
          WORLD_UP,
          getDirectionalArrowRotation(position.heading),
        );
        return {
          x: relativeX,
          y: point.y - mapCenter.y,
          z: point.z - mapCenter.z,
          rotation: HEADING_QUATERNION.clone(),
        };
      });

      markerMeshes = markerMeshes.map((mesh, index) => (
        ensureInstanceCapacity(scene, markerMeshes, index, positions.length)
      ));
      const [activeArrowMesh, activeBaseMesh] = markerMeshes;
      activeArrowMesh.count = positions.length;
      activeBaseMesh.count = positions.length;

      transforms.forEach(({ x, y, z, rotation }, index) => {
        dummy.position.set(x, y, z + markerScale * 0.035);
        dummy.quaternion.copy(rotation);
        dummy.scale.setScalar(markerScale);
        dummy.updateMatrix();
        activeArrowMesh.setMatrixAt(index, dummy.matrix);

        dummy.position.set(x, y, z + markerScale * 0.0475);
        dummy.quaternion.identity();
        dummy.scale.setScalar(markerScale);
        dummy.updateMatrix();
        activeBaseMesh.setMatrixAt(index, dummy.matrix);
      });
      activeArrowMesh.instanceMatrix.needsUpdate = true;
      activeBaseMesh.instanceMatrix.needsUpdate = true;

      renderer.resetState();
      const canvas = map.getCanvas();
      renderer.setViewport(0, 0, canvas.width, canvas.height);
      renderer.render(scene, camera);

      const instanceCount = activeArrowMesh.count;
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
          if (Array.isArray(object.material)) {
            object.material.forEach((material) => material.dispose());
          } else {
            object.material?.dispose();
          }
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
