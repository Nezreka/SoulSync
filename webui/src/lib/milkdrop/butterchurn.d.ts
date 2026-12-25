declare module 'butterchurn' {
  export interface ButterchurnVisualizer {
    gl: WebGL2RenderingContext;
    loadPreset(preset: unknown, blendSeconds?: number): Promise<void>;
    loadExtraImages(images: Record<string, unknown>): void;
    setRendererSize(width: number, height: number): void;
    render(opts?: {
      audioLevels?: {
        timeByteArray: Uint8Array;
        timeByteArrayL: Uint8Array;
        timeByteArrayR: Uint8Array;
      };
      elapsedTime?: number;
    }): unknown;
    loseGLContext(): void;
  }
  const butterchurn: {
    createVisualizer(
      context: AudioContext | null,
      canvas: HTMLCanvasElement,
      opts: { width: number; height: number; pixelRatio?: number; onlyUseWASM?: boolean },
    ): ButterchurnVisualizer;
  };
  export default butterchurn;
}

declare module 'butterchurn-presets/dist/*.min.js' {
  const pack: Record<string, unknown> | { default: Record<string, unknown> };
  export default pack;
}
