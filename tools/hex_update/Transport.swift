import Darwin
import Foundation

func allowedRedirect(_ url: URL, asset: Bool, redirects: Int) -> Bool {
    guard asset, redirects == 0, url.scheme == "https", url.port == nil,
          url.user == nil, url.password == nil, url.fragment == nil,
          let host = url.host else { return false }
    return host == "release-assets.githubusercontent.com" || host == "objects.githubusercontent.com"
}

#if !UPDATE_FIXTURES
// The delegate queue is serial. Only read its result after the completion
// semaphore fires. Reject a response over its bound as it arrives, even if
// Content-Length is absent or false.
private final class Transfer: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    let limit: Int
    let asset: Bool
    let done = DispatchSemaphore(value: 0)
    private var accepted = false
    private var redirects = 0
    private var bytes = Data()
    private var archive: FileHandle?
    private var received = 0
    private var success = false

    init(limit: Int, asset: Bool) {
        self.limit = limit
        self.asset = asset
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        guard let url = request.url, allowedRedirect(url, asset: asset, redirects: redirects)
        else { return completionHandler(nil) }
        redirects += 1
        var clean = URLRequest(url: url)
        clean.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
        completionHandler(clean)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        let length = response.expectedContentLength
        accepted = (response as? HTTPURLResponse)?.statusCode == 200 &&
            (length < 0 || (length <= limit && (!asset || length == limit)))
        completionHandler(accepted ? .allow : .cancel)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard accepted, data.count <= limit - received else {
            accepted = false
            dataTask.cancel()
            return
        }
        do {
            if let archive { try archive.write(contentsOf: data) }
            else { bytes.append(data) }
            received += data.count
        } catch {
            accepted = false
            dataTask.cancel()
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        success = error == nil && accepted && received > 0 && (!asset || received == limit)
        done.signal()
    }

    func fetch(_ url: URL) throws -> Data {
        // Hold the archive in an unlinked temporary file, not a growing
        // heap buffer. Its read-only mapping dies before the user idle wait.
        if asset {
            let tmp = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            let fd = open(tmp.path, O_CREAT | O_EXCL | O_NOFOLLOW | O_RDWR | O_CLOEXEC, 0o600)
            guard fd >= 0 else { throw UpdateError.storage }
            archive = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
            guard unlink(tmp.path) == 0 else { throw UpdateError.storage }
        }
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.urlCredentialStorage = nil
        config.urlCache = nil
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.timeoutIntervalForRequest = 20
        config.timeoutIntervalForResource = asset ? 300 : 30
        let session = URLSession(configuration: config, delegate: self, delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        var request = URLRequest(url: url)
        request.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
        session.dataTask(with: request).resume()
        guard done.wait(timeout: .now() + config.timeoutIntervalForResource + 5) == .success, success
        else { throw UpdateError.network }
        if let archive {
            try archive.synchronize()
            guard let base = mmap(nil, limit, PROT_READ, MAP_PRIVATE, archive.fileDescriptor, 0),
                  base != MAP_FAILED else { throw UpdateError.storage }
            return Data(bytesNoCopy: base, count: limit, deallocator: .unmap)
        }
        return bytes
    }
}

func download(_ url: URL, _ limit: Int) throws -> Data {
    try Transfer(limit: limit, asset: url != Channel.feed).fetch(url)
}
#endif
