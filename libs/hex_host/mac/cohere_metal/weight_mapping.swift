import Metal

/// Start wiring the read-only mapping while Engine builds its tables and
/// pipelines. This hint is optional, so allocation failure needs no fallback.
@discardableResult
func prefetchWeights(_ weights: MTLBuffer, on queue: MTLCommandQueue, scratch: MTLBuffer? = nil) -> MTLCommandBuffer? {
    guard weights.length >= 4,
          let dst = scratch ?? queue.device.makeBuffer(length: 4, options: .storageModePrivate),
          let command = queue.makeCommandBuffer(),
          let blit = command.makeBlitCommandEncoder() else { return nil }
    blit.copy(from: weights, sourceOffset: 0, to: dst, destinationOffset: 0, size: 4)
    blit.endEncoding()
    // The normal command buffer retains both resources through completion,
    // including the mapping's munmap deallocator if Engine.init later throws.
    // Inference uses this same queue and never consumes the scratch bytes.
    command.commit()
    return command
}
