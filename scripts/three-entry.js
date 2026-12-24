// Rebuild docassist/static/vendor/three.min.js (three 0.188.0):
//   npm install three@0.188.0 && npx esbuild scripts/three-entry.js --bundle --format=esm --minify --legal-comments=eof --outfile=docassist/static/vendor/three.min.js
export { WebGLRenderer, Scene, PerspectiveCamera, Group, Mesh, PlaneGeometry, BufferGeometry, BufferAttribute, Points, ShaderMaterial, MeshBasicMaterial, TextureLoader, CanvasTexture, Texture, Vector2, Vector3, Vector4, Color, SRGBColorSpace, LinearFilter, LinearMipmapLinearFilter, AdditiveBlending, DoubleSide, MathUtils } from "three";
