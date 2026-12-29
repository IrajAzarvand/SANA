import * as THREE from 'three';
import sedanMarkerUrl from './white-sedan.webp';
import { getNextInstanceCapacity, getVehicleSpriteRotation, getVehicleSpriteWidth } from './vehicle3DMath.js';

const VEHICLE_LENGTH = 4.36;
// The supplied transparent sedan artwork is 160×55; preserve its native 2.91:1 ratio.
const VEHICLE_WIDTH = getVehicleSpriteWidth(VEHICLE_LENGTH, 160, 55);

function createVehiclePart(texture) {
  const geometry = new THREE.PlaneGeometry(VEHICLE_LENGTH, VEHICLE_WIDTH);
  const material = new THREE.MeshBasicMaterial({
    map: texture,
    transparent: true,
    alphaTest: 0.015,
    depthWrite: false,
    side: THREE.DoubleSide,
    toneMapped: false,
  });
  return { geometry, material };
}

export function createVehicle3DLayer(maplibre) {
  let map = null;
  let renderer = null;
  let camera = null;
  let mesh = null;
  let positions = [];
  let texture = null;
  const dummy = new THREE.Object3D();

  const layer = {
    id: 'sana-live-vehicle-3d',
    type: 'custom',
    renderingMode: '3d',

    onAdd(mapInstance, gl) {
      map = mapInstance;
      camera = new THREE.Camera();
      texture = new THREE.TextureLoader().load(sedanMarkerUrl, () => {
        map?.triggerRepaint();
        layer.onTextureLoaded?.();
      });
      texture.colorSpace = THREE.SRGBColorSpace;
      texture.anisotropy = 8;
      texture.generateMipmaps = true;
      texture.minFilter = THREE.LinearMipmapLinearFilter;
      texture.magFilter = THREE.LinearFilter;
      const part = createVehiclePart(texture);
      mesh = new THREE.InstancedMesh(part.geometry, part.material, 32);
      mesh.count = 0;
      mesh.frustumCulled = false;
      mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
      const scene = new THREE.Scene();
      scene.add(mesh);
      layer.scene = scene;

      renderer = new THREE.WebGLRenderer({
        canvas: map.getCanvas(),
        context: gl,
        antialias: true,
      });
      renderer.autoClear = false;
      renderer.outputColorSpace = THREE.SRGBColorSpace;
      renderer.toneMapping = THREE.NoToneMapping;
    },

    setPositions(nextPositions) {
      positions = nextPositions.filter((position) => (
        Number.isFinite(Number(position.latitude))
        && Number.isFinite(Number(position.longitude))
      ));
      if (map) map.triggerRepaint();
    },

    render(_gl, args) {
      if (!renderer || !camera || !map || !mesh) return;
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
        mesh.count = 0;
        return;
      }

      const worldUnitsPerPixel = 1 / (512 * (2 ** zoom));
      const scale = (42 * worldUnitsPerPixel) / VEHICLE_LENGTH;
      const transforms = positions.map((position) => {
        const point = maplibre.MercatorCoordinate.fromLngLat(
          [Number(position.longitude), Number(position.latitude)],
          0,
        );
        let relativeX = point.x - mapCenter.x;
        if (relativeX > 0.5) relativeX -= 1;
        if (relativeX < -0.5) relativeX += 1;
        return {
          x: relativeX,
          y: point.y - mapCenter.y,
          z: point.z - mapCenter.z,
          rotation: getVehicleSpriteRotation(position.heading),
        };
      });

      if (positions.length > mesh.instanceMatrix.count) {
        const replacement = new THREE.InstancedMesh(
          mesh.geometry,
          mesh.material,
          getNextInstanceCapacity(mesh.instanceMatrix.count, positions.length),
        );
        replacement.count = 0;
        replacement.frustumCulled = false;
        replacement.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
        layer.scene.remove(mesh);
        mesh.dispose();
        layer.scene.add(replacement);
        mesh = replacement;
      }

      mesh.count = positions.length;
      transforms.forEach(({ x, y, z, rotation }, index) => {
        dummy.position.set(x, y, z + scale * 0.035);
        dummy.rotation.set(0, 0, rotation);
        dummy.scale.set(scale, scale, scale);
        dummy.updateMatrix();
        mesh.setMatrixAt(index, dummy.matrix);
      });
      mesh.instanceMatrix.needsUpdate = true;

      renderer.resetState();
      const canvas = map.getCanvas();
      renderer.setViewport(0, 0, canvas.width, canvas.height);
      renderer.render(layer.scene, camera);
    },

    onRemove() {
      mesh?.geometry.dispose();
      mesh?.material.dispose();
      texture?.dispose();
      mesh = null;
      layer.scene = null;
      renderer?.dispose();
      renderer = null;
      camera = null;
      map = null;
      positions = [];
      texture = null;
    },
  };

  return layer;
}
