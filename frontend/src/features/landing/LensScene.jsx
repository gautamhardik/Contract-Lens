import { useEffect, useMemo, useRef, useState } from 'react';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import * as THREE from 'three';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';

/**
 * The landing-page scene: a glass lens drifting over floating contract pages.
 *
 * - The pages are plain meshes with a texture drawn on a 2D canvas (grey text lines,
 *   one amber "highlighted" clause), so nothing is downloaded.
 * - The lens glass uses physical transmission: three.js renders the pages into a
 *   buffer and the glass refracts it, which is what bends the pages behind the lens.
 * - `progress` (a ref, 0..1) is the page scroll position. As it grows, the scattered
 *   pages gather into a tidy deck and the lens travels across the screen.
 */

const PAGE_W = 1.5;
const PAGE_H = 2.05;
const PAGE_COUNT = 16;

function cssVar(name, fallback) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

// Deterministic pseudo-random numbers, so the layout is the same on every visit.
function mulberry32(seed) {
  let a = seed;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function makePageTexture(seed, colors) {
  const rand = mulberry32(seed);
  const w = 384;
  const h = Math.round((w * PAGE_H) / PAGE_W);
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');

  ctx.fillStyle = colors.page;
  ctx.fillRect(0, 0, w, h);

  const margin = 44;
  // Title block
  ctx.fillStyle = colors.ink;
  ctx.fillRect(margin, 52, 150 + rand() * 90, 12);
  ctx.fillStyle = colors.line;
  ctx.fillRect(margin, 78, 90 + rand() * 60, 6);

  // Body lines; one run of lines is the highlighted clause.
  const highlightAt = 5 + Math.floor(rand() * 14);
  let y = 126;
  let row = 0;
  while (y < h - 70) {
    const paragraphEnd = rand() < 0.16;
    const lineW = (w - margin * 2) * (paragraphEnd ? 0.3 + rand() * 0.4 : 0.86 + rand() * 0.14);
    const highlighted = row >= highlightAt && row < highlightAt + 2;
    if (highlighted) {
      ctx.fillStyle = colors.highlightBg;
      ctx.fillRect(margin - 8, y - 6, w - margin * 2 + 16, 17);
      ctx.fillStyle = colors.highlight;
    } else {
      ctx.fillStyle = colors.line;
    }
    ctx.fillRect(margin, y, lineW, 5);
    y += paragraphEnd ? 30 : 16;
    row += 1;
  }

  // Footer rule and page number
  ctx.fillStyle = colors.line;
  ctx.fillRect(margin, h - 46, w - margin * 2, 1);
  ctx.fillRect(w / 2 - 10, h - 34, 20, 5);

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  // ShapeGeometry's UVs are the raw x/y positions: map them onto the texture.
  tex.repeat.set(1 / PAGE_W, 1 / PAGE_H);
  tex.offset.set(0.5, 0.5);
  return tex;
}

function roundedRectShape(w, h, r) {
  const x = -w / 2;
  const y = -h / 2;
  const s = new THREE.Shape();
  s.moveTo(x + r, y);
  s.lineTo(x + w - r, y);
  s.quadraticCurveTo(x + w, y, x + w, y + r);
  s.lineTo(x + w, y + h - r);
  s.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  s.lineTo(x + r, y + h);
  s.quadraticCurveTo(x, y + h, x, y + h - r);
  s.lineTo(x, y + r);
  s.quadraticCurveTo(x, y, x + r, y);
  return s;
}

function Environment() {
  const { gl, scene } = useThree();
  useEffect(() => {
    const pmrem = new THREE.PMREMGenerator(gl);
    const env = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environment = env;
    return () => {
      scene.environment = null;
      env.dispose();
      pmrem.dispose();
    };
  }, [gl, scene]);
  return null;
}

function Pages({ progress, theme, compact }) {
  const group = useRef();
  const colors = useMemo(
    () => ({
      page: cssVar('--scene-page', '#1a1d29'),
      line: cssVar('--scene-line', '#4a5070'),
      ink: theme === 'light' ? '#2a2d3a' : '#eef0fb',
      highlight: theme === 'light' ? '#d97706' : '#ffc46b',
      highlightBg: theme === 'light' ? 'rgba(245,166,35,0.22)' : 'rgba(255,196,107,0.16)',
    }),
    [theme],
  );

  const geometry = useMemo(() => new THREE.ShapeGeometry(roundedRectShape(PAGE_W, PAGE_H, 0.07), 6), []);
  const textures = useMemo(() => [11, 23, 37, 53, 71].map((s) => makePageTexture(s, colors)), [colors]);
  useEffect(() => () => textures.forEach((t) => t.dispose()), [textures]);
  useEffect(() => () => geometry.dispose(), [geometry]);

  const pages = useMemo(() => {
    const rand = mulberry32(7);
    const count = compact ? 10 : PAGE_COUNT;
    return Array.from({ length: count }, (_, i) => {
      const angle = (i / count) * Math.PI * 2 + rand() * 0.5;
      const radius = 2.6 + rand() * 3.4;
      const spread = compact ? 0.62 : 1;
      return {
        // Scattered: a loose cloud around the lens.
        from: new THREE.Vector3(Math.cos(angle) * radius * 1.25 * spread, Math.sin(angle) * radius * 0.72, -1.2 - rand() * 5.5),
        fromRot: new THREE.Euler((rand() - 0.5) * 0.9, (rand() - 0.5) * 1.1, (rand() - 0.5) * 0.7),
        // Gathered: a fanned deck, like papers squared up on a desk.
        to: new THREE.Vector3((i - count / 2) * 0.05, (i - count / 2) * 0.012, -2.4 - i * 0.07),
        toRot: new THREE.Euler(-0.1, 0.32, (i - count / 2) * 0.014),
        phase: rand() * Math.PI * 2,
        speed: 0.25 + rand() * 0.35,
        tex: i % 5,
      };
    });
  }, [compact]);

  const tmpQ = useMemo(() => ({ a: new THREE.Quaternion(), b: new THREE.Quaternion() }), []);

  useFrame(({ clock }) => {
    if (!group.current) return;
    const t = clock.elapsedTime;
    // Gather between 35% and 80% of the scroll.
    const g = THREE.MathUtils.smootherstep(progress.current, 0.35, 0.8);
    group.current.children.forEach((mesh, i) => {
      const p = pages[i];
      if (!p) return;
      const bob = Math.sin(t * p.speed + p.phase) * 0.16 * (1 - g);
      mesh.position.lerpVectors(p.from, p.to, g);
      mesh.position.y += bob;
      tmpQ.a.setFromEuler(p.fromRot);
      tmpQ.b.setFromEuler(p.toRot);
      mesh.quaternion.slerpQuaternions(tmpQ.a, tmpQ.b, g);
      mesh.rotateY(Math.sin(t * p.speed * 0.6 + p.phase) * 0.12 * (1 - g));
    });
    group.current.rotation.y = Math.sin(t * 0.08) * 0.1 * (1 - g);
  });

  return (
    <group ref={group}>
      {pages.map((p, i) => (
        <mesh key={i} geometry={geometry}>
          <meshStandardMaterial
            map={textures[p.tex]}
            emissiveMap={textures[p.tex]}
            emissive="#ffffff"
            emissiveIntensity={theme === 'light' ? 0.35 : 0.6}
            roughness={0.82}
            metalness={0}
            side={THREE.DoubleSide}
          />
        </mesh>
      ))}
    </group>
  );
}

function Lens({ progress, theme, compact }) {
  const group = useRef();
  const ring = useRef();
  const target = useMemo(() => new THREE.Vector3(), []);

  useFrame(({ pointer, clock, viewport }, delta) => {
    if (!group.current) return;
    const t = clock.elapsedTime;
    const p = progress.current;
    // Path across the page: right of the headline, then left, then centre.
    // `side` keeps the lens inside the screen on any aspect ratio.
    const side = Math.min(2.6, viewport.width * 0.2);
    const baseX = compact ? 0 : THREE.MathUtils.lerp(side, -side, THREE.MathUtils.smootherstep(p, 0.05, 0.45));
    const settle = THREE.MathUtils.smootherstep(p, 0.6, 0.95);
    const x = THREE.MathUtils.lerp(baseX, 0, settle);
    const y = compact ? 1.35 * (1 - settle) : 0.1;
    target.set(x + pointer.x * 0.55, y + pointer.y * 0.4 + Math.sin(t * 0.7) * 0.08, 1.2);
    group.current.position.lerp(target, 1 - Math.exp(-delta * 3.2));
    group.current.rotation.x = THREE.MathUtils.lerp(group.current.rotation.x, -pointer.y * 0.28, 0.06);
    group.current.rotation.y = THREE.MathUtils.lerp(group.current.rotation.y, pointer.x * 0.36 + Math.sin(t * 0.3) * 0.12, 0.06);
    const s = (compact ? 0.7 : 0.86) * (1 + settle * 0.3);
    group.current.scale.setScalar(s);
    if (ring.current) ring.current.rotation.z = t * 0.12;
  });

  const light = theme === 'light';
  return (
    <group ref={group} position={[2.35, 0.1, 1.2]}>
      {/* Glass */}
      <mesh scale={[1, 1, 0.2]}>
        <sphereGeometry args={[1.22, 64, 48]} />
        <meshPhysicalMaterial
          transmission={1}
          thickness={0.9}
          ior={1.32}
          roughness={0.015}
          metalness={0}
          clearcoat={1}
          clearcoatRoughness={0.05}
          iridescence={0.55}
          iridescenceIOR={1.3}
          attenuationColor={light ? '#b7a8ff' : '#b9a8ff'}
          attenuationDistance={light ? 2.2 : 9}
          envMapIntensity={light ? 0.3 : 0.8}
          color={light ? '#ddd5ff' : '#ffffff'}
        />
      </mesh>
      {/* Rim */}
      <mesh ref={ring}>
        <torusGeometry args={[1.26, 0.075, 32, 160]} />
        <meshStandardMaterial color={light ? '#4a36d6' : '#cfc4ff'} metalness={1} roughness={0.14} envMapIntensity={2.2} emissive={light ? '#2a1c8a' : '#3a2a99'} emissiveIntensity={0.5} />
      </mesh>
      <mesh rotation={[0, 0, 0.6]}>
        <torusGeometry args={[1.39, 0.012, 12, 160]} />
        <meshBasicMaterial color="#2fd6f0" transparent opacity={0.8} />
      </mesh>
      {/* Handle, as in the logo. Left out on phones, where it would reach past the edge. */}
      {!compact && (
        <group rotation={[0, 0, Math.PI / 4]}>
          <mesh position={[0, -1.52, 0]}>
            <cylinderGeometry args={[0.065, 0.065, 0.42, 24]} />
            <meshStandardMaterial color={light ? '#6b63a8' : '#cfd3ea'} metalness={1} roughness={0.2} envMapIntensity={2} />
          </mesh>
          <mesh position={[0, -2.2, 0]}>
            <capsuleGeometry args={[0.125, 0.82, 12, 32]} />
            <meshStandardMaterial color={light ? '#4a36d6' : '#7a5cff'} metalness={0.7} roughness={0.28} envMapIntensity={1.6} emissive="#2a1c8a" emissiveIntensity={0.35} />
          </mesh>
        </group>
      )}
    </group>
  );
}

function Dust({ theme, compact }) {
  const points = useRef();
  const geometry = useMemo(() => {
    const rand = mulberry32(99);
    const count = compact ? 160 : 340;
    const positions = new Float32Array(count * 3);
    for (let i = 0; i < count; i += 1) {
      positions[i * 3] = (rand() - 0.5) * 22;
      positions[i * 3 + 1] = (rand() - 0.5) * 12;
      positions[i * 3 + 2] = -8 + rand() * 9;
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    return g;
  }, [compact]);
  useEffect(() => () => geometry.dispose(), [geometry]);

  useFrame(({ clock }) => {
    if (points.current) {
      points.current.rotation.y = clock.elapsedTime * 0.012;
      points.current.position.y = Math.sin(clock.elapsedTime * 0.1) * 0.3;
    }
  });

  return (
    <points ref={points} geometry={geometry}>
      <pointsMaterial
        size={0.035}
        sizeAttenuation
        color={theme === 'light' ? '#5b3df5' : '#b9c4ff'}
        transparent
        opacity={theme === 'light' ? 0.35 : 0.6}
        depthWrite={false}
      />
    </points>
  );
}

function Lights() {
  const violet = useRef();
  const cyan = useRef();
  useFrame(({ clock }) => {
    const t = clock.elapsedTime * 0.35;
    if (violet.current) violet.current.position.set(Math.cos(t) * 5, 2.5, 3 + Math.sin(t) * 2);
    if (cyan.current) cyan.current.position.set(Math.cos(t + Math.PI) * 5, -2, 3 + Math.sin(t + Math.PI) * 2);
  });
  return (
    <>
      <ambientLight intensity={0.9} />
      <directionalLight position={[3, 5, 6]} intensity={1.6} />
      <pointLight ref={violet} color="#8b6cff" intensity={26} distance={16} />
      <pointLight ref={cyan} color="#2fd6f0" intensity={18} distance={16} />
    </>
  );
}

export default function LensScene({ progress, theme = 'dark', onReady }) {
  const [compact, setCompact] = useState(() => window.innerWidth < 820);
  const [visible, setVisible] = useState(() => !document.hidden);

  useEffect(() => {
    const onResize = () => setCompact(window.innerWidth < 820);
    const onVisibility = () => setVisible(!document.hidden);
    window.addEventListener('resize', onResize);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.removeEventListener('resize', onResize);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, []);

  return (
    <Canvas
      dpr={[1, 1.75]}
      camera={{ fov: 36, position: [0, 0, 9], near: 0.1, far: 60 }}
      gl={{ antialias: true, alpha: true, powerPreference: 'high-performance' }}
      frameloop={visible ? 'always' : 'never'}
      // Listen on the window: the page content sits above the canvas.
      eventSource={document.body}
      eventPrefix="client"
      onCreated={({ gl }) => {
        gl.toneMapping = THREE.ACESFilmicToneMapping;
        gl.toneMappingExposure = theme === 'light' ? 1.15 : 1.0;
        if (onReady) onReady();
      }}
      style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}
      aria-hidden="true"
    >
      <Environment />
      <Lights />
      <Pages progress={progress} theme={theme} compact={compact} />
      <Dust theme={theme} compact={compact} />
      <Lens progress={progress} theme={theme} compact={compact} />
    </Canvas>
  );
}
