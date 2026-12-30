import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import vehicleModelUrl from './realistic-modern-car.glb?url';
import { getNextInstanceCapacity, getVehicleModelScale } from './vehicle3DMath.js';

const VEHICLE_MODEL_URL = vehicleModelUrl;
const MODEL_LENGTH_METERS = 1.9;
const INITIAL_INSTANCE_CAPACITY = 32;
const WORLD_UP = new THREE.Vector3(0, 0, 1);
const MODEL_UP_ALIGNMENT = new THREE.Quaternion().setFromEuler(
  new THREE.Euler(Math.PI / 2, 0, 0),
);
// The downloaded GLB's body is vertically inverted relative to its declared
// Y-up convention. Roll around its longitudinal Z axis before map alignment:
// this flips roof/underbody while preserving the +Z nose and GPS heading.
const MODEL_ROOF_ALIGNMENT = new THREE.Quaternion().setFromAxisAngle(
  new THREE.Vector3(0, 0, 1),
  Math.PI,
);
const HEADING_QUATERNION = new THREE.Quaternion();
const dummy = new THREE.Object3D();

function createInstancedVehicle(scene) {
  scene.updateMatrixWorld(true);
  const sourceMeshes = [];
  scene.traverse((object) => {
    if (object.isMesh && object.geometry && object.material) {
      sourceMeshes.push(object);
    }
  });
  if (!sourceMeshes.length) {
    throw new Error('The local vehicle GLB contains no renderable mesh.');
  }

  const modelBounds = new THREE.Box3().setFromObject(scene);
  if (modelBounds.isEmpty()) {
    throw new Error('The local vehicle GLB has empty geometry bounds.');
  }
  const center = modelBounds.getCenter(new THREE.Vector3());
  // In this asset the roof is on the lower-Y side and the underbody is on
  // the higher-Y side; after the local 180° roll, max-Y becomes ground-facing.
  const modelBottom = modelBounds.max.y;

  // The GLB's long axis and nose are along +Z. Its vertical orientation is
  // inverted in the actual mesh, so MODEL_ROOF_ALIGNMENT flips the roof upward
  // without changing the nose direction. MODEL_UP_ALIGNMENT then maps local
  // +Y to map altitude +Z and the +Z nose to north (-Mercator Y).
  const geometryBySource = sourceMeshes.map((source) => {
    const geometry = source.geometry.clone();
    geometry.applyMatrix4(source.matrixWorld);
    geometry.translate(-center.x, -modelBottom, -center.z);
    geometry.computeBoundingBox();
    geometry.computeBoundingSphere();
    const material = Array.isArray(source.material)
      ? source.material[0]
      : source.material;
    return { geometry, material };
  });

  return geometryBySource.map(({ geometry, material }) => {
    const instanced = new THREE.InstancedMesh(
      geometry,
      material,
      INITIAL_INSTANCE_CAPACITY,
    );
    instanced.count = 0;
    instanced.frustumCulled = false;
    instanced.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    return instanced;
  });
}

export function createVehicle3DLayer(maplibre) {
  let map = null;
  let renderer = null;
  let camera = null;
  let scene = null;
  let vehicleMeshes = [];
  let positions = [];
  let modelLoaded = false;
  let removed = false;
  let lastRenderStatus = '';

  const layer = {
    id: 'sana-live-vehicle-3d',
    type: 'custom',
    renderingMode: '3d',

    onAdd(mapInstance, gl) {
      map = mapInstance;
      camera = new THREE.Camera();
      scene = new THREE.Scene();
      scene.add(new THREE.AmbientLight(0xffffff, 2.0));
      const keyLight = new THREE.DirectionalLight(0xffffff, 2.2);
      keyLight.position.set(-3, -4, 8);
      scene.add(keyLight);

      renderer = new THREE.WebGLRenderer({
        canvas: map.getCanvas(),
        context: gl,
        antialias: true,
      });
      renderer.autoClear = false;
      renderer.outputColorSpace = THREE.SRGBColorSpace;
      renderer.toneMapping = THREE.NoToneMapping;

      const loader = new GLTFLoader();
      loader.load(
        VEHICLE_MODEL_URL,
        (gltf) => {
          if (removed || !map) return;
          try {
            vehicleMeshes = createInstancedVehicle(gltf.scene);
            vehicleMeshes.forEach((mesh) => scene.add(mesh));
            modelLoaded = true;
            layer.onModelLoaded?.();
            map.triggerRepaint();
          } catch (error) {
            layer.onModelError?.(error);
          }
        },
        undefined,
        (error) => {
          if (!removed) layer.onModelError?.(error);
        },
      );
    },

    setPositions(nextPositions) {
      positions = nextPositions.filter((position) => (
        Number.isFinite(Number(position.latitude))
        && Number.isFinite(Number(position.longitude))
      ));
      if (map) map.triggerRepaint();
    },

    render(_gl, args) {
      if (!renderer || !camera || !map || !modelLoaded || !vehicleMeshes.length) return;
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
        vehicleMeshes.forEach((mesh) => { mesh.count = 0; });
        if (lastRenderStatus !== '0:false') {
          lastRenderStatus = '0:false';
          layer.onRenderStatus?.({ instanceCount: 0, rendered: false });
        }
        return;
      }

      // Keep the car at a legible marker size in screen pixels. Converting its
      // physical 4.4m length directly to Mercator units made it sub-pixel at
      // the zoom levels where the fallback circle disappears.
      const modelScale = getVehicleModelScale(zoom, MODEL_LENGTH_METERS, 40);
      const transforms = positions.map((position) => {
        const point = maplibre.MercatorCoordinate.fromLngLat(
          [Number(position.longitude), Number(position.latitude)],
          0,
        );
        let relativeX = point.x - mapCenter.x;
        if (relativeX > 0.5) relativeX -= 1;
        if (relativeX < -0.5) relativeX += 1;
        const heading = ((Number(position.heading) || 0) % 360 + 360) % 360;
        HEADING_QUATERNION.setFromAxisAngle(WORLD_UP, (heading * Math.PI) / 180);
        return {
          x: relativeX,
          y: point.y - mapCenter.y,
          z: point.z - mapCenter.z,
          scale: modelScale,
          rotation: HEADING_QUATERNION.clone()
            .multiply(MODEL_UP_ALIGNMENT)
            .multiply(MODEL_ROOF_ALIGNMENT),
        };
      });

      vehicleMeshes.forEach((mesh) => {
        if (positions.length > mesh.instanceMatrix.count) {
          const replacement = new THREE.InstancedMesh(
            mesh.geometry,
            mesh.material,
            getNextInstanceCapacity(mesh.instanceMatrix.count, positions.length),
          );
          replacement.count = 0;
          replacement.frustumCulled = false;
          replacement.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
          scene.remove(mesh);
          mesh.dispose();
          scene.add(replacement);
          vehicleMeshes[vehicleMeshes.indexOf(mesh)] = replacement;
        }
      });

      vehicleMeshes.forEach((mesh) => {
        mesh.count = positions.length;
        transforms.forEach(({ x, y, z, scale, rotation }, index) => {
          dummy.position.set(x, y, z + scale * 0.025);
          dummy.quaternion.copy(rotation);
          dummy.scale.setScalar(scale);
          dummy.updateMatrix();
          mesh.setMatrixAt(index, dummy.matrix);
        });
        mesh.instanceMatrix.needsUpdate = true;
      });

      renderer.resetState();
      const canvas = map.getCanvas();
      renderer.setViewport(0, 0, canvas.width, canvas.height);
      renderer.render(scene, camera);
      const instanceCount = vehicleMeshes.reduce((total, mesh) => total + mesh.count, 0);
      const rendered = instanceCount > 0 && renderer.info.render.calls > 0;
      const renderStatus = `${instanceCount}:${rendered}`;
      if (renderStatus !== lastRenderStatus) {
        lastRenderStatus = renderStatus;
        layer.onRenderStatus?.({ instanceCount, rendered });
      }
    },

    onRemove() {
      removed = true;
      vehicleMeshes.forEach((mesh) => {
        mesh.geometry.dispose();
        mesh.material.dispose();
        mesh.dispose();
      });
      vehicleMeshes = [];
      scene = null;
      renderer?.dispose();
      renderer = null;
      camera = null;
      map = null;
      positions = [];
      modelLoaded = false;
    },
  };

  return layer;
}
