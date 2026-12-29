import Foundation

/// Resolves the `CohereMetalKernels` resource directory without SwiftPM's
/// generated `Bundle.module` accessor (which looks in the `.app` root and an
/// absolute build-machine path, then `fatalError`s).
internal enum CohereMetalKernels {
    private static let folderName = "CohereMetalKernels"
    private static let markerFile = "Kernels.metal"

    /// A bundle whose resource lookups always return `nil`, so cohere-metal
    /// throws `EngineError.missingKernels` instead of aborting.
    private final class MissingKernelsBundle: Bundle, @unchecked Sendable {
        override func url(forResource name: String?, withExtension ext: String?) -> URL? {
            nil
        }

        override func url(
            forResource name: String?,
            withExtension ext: String?,
            subdirectory subpath: String?
        ) -> URL? {
            nil
        }
    }

    /// Fallback bundle backed directly by a plain directory on disk in case
    /// `Bundle(url:)` declines a folder without an `Info.plist`.
    private final class FolderResourceBundle: Bundle, @unchecked Sendable {
        private let folderURL: URL

        init(folderURL: URL) {
            self.folderURL = folderURL
            super.init()
        }

        override func url(forResource name: String?, withExtension ext: String?) -> URL? {
            resolve(name: name, ext: ext, subdirectory: nil)
        }

        override func url(
            forResource name: String?,
            withExtension ext: String?,
            subdirectory subpath: String?
        ) -> URL? {
            resolve(name: name, ext: ext, subdirectory: subpath)
        }

        private func resolve(name: String?, ext: String?, subdirectory: String?) -> URL? {
            guard let name, !name.isEmpty else { return nil }
            var base = folderURL
            if let subdirectory, !subdirectory.isEmpty {
                base = base.appendingPathComponent(subdirectory, isDirectory: true)
            }
            let filename: String
            if let ext, !ext.isEmpty {
                filename = "\(name).\(ext)"
            } else {
                filename = name
            }
            let candidate = base.appendingPathComponent(filename, isDirectory: false)
            return FileManager.default.fileExists(atPath: candidate.path) ? candidate : nil
        }
    }

    private struct Resolution {
        let folderURL: URL?
        let bundle: Bundle
    }

    private static let resolution: Resolution = {
        let fm = FileManager.default
        var candidates: [URL] = []

        func appendCandidate(_ url: URL) {
            let standardized = url.standardizedFileURL
            if !candidates.contains(where: { $0.path == standardized.path }) {
                candidates.append(standardized)
            }
        }

        // (a) Shipped app bundle: <App>.app/Contents/Resources/CohereMetalKernels
        if let resourceURL = Bundle.main.resourceURL {
            appendCandidate(resourceURL.appendingPathComponent(folderName, isDirectory: true))
        }

        // The experimental CLI carries its own pinned kernels. Never pick
        // up a different fork's kernels by walking up the directory tree.
        if Bundle.main.bundleURL.pathExtension != "app",
           let executableURL = Bundle.main.executableURL
        {
            let resolvedExeDir = executableURL.resolvingSymlinksInPath().deletingLastPathComponent()
            appendCandidate(resolvedExeDir.appendingPathComponent(folderName, isDirectory: true))
        }

        for folder in candidates {
            let kernelsFile = folder.appendingPathComponent(markerFile, isDirectory: false)
            guard fm.fileExists(atPath: kernelsFile.path) else { continue }

            let bundle: Bundle
            if let realBundle = Bundle(url: folder),
               realBundle.url(forResource: "Kernels", withExtension: "metal") != nil
            {
                bundle = realBundle
            } else {
                bundle = FolderResourceBundle(folderURL: folder)
            }

            return Resolution(folderURL: folder, bundle: bundle)
        }

        fputs("[hex-cohere-metal] kernels folder: not found\n", stderr)
        return Resolution(folderURL: nil, bundle: MissingKernelsBundle())
    }()

    static var folderURL: URL? { resolution.folderURL }
    static var bundle: Bundle { resolution.bundle }
}

extension Foundation.Bundle {
    static let module: Bundle = CohereMetalKernels.bundle
}
