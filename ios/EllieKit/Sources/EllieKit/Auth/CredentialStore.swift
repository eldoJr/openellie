import Foundation
import Security

/// Where the device token is kept. The app uses the Keychain; tests use memory.
public protocol CredentialStore: Sendable {
    func load() throws -> BrainCredentials?
    func save(_ credentials: BrainCredentials) throws
    func delete() throws
}

public enum CredentialStoreError: Error, Equatable {
    case keychain(OSStatus)
}

/// Keychain item readable only on this phone, after it was unlocked once since start-up.
/// It is never synced to iCloud and is not included in backups to other devices.
public struct KeychainCredentialStore: CredentialStore {
    private let service: String
    private let account = "device"

    public init(service: String = "dev.openellie.brain") {
        self.service = service
    }

    private var query: [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
    }

    public func load() throws -> BrainCredentials? {
        var q = query
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        let status = SecItemCopyMatching(q as CFDictionary, &item)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = item as? Data else {
            throw CredentialStoreError.keychain(status)
        }
        return try? JSONDecoder().decode(BrainCredentials.self, from: data)
    }

    public func save(_ credentials: BrainCredentials) throws {
        let data = try JSONEncoder().encode(credentials)
        try delete()
        var q = query
        q[kSecValueData as String] = data
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        let status = SecItemAdd(q as CFDictionary, nil)
        guard status == errSecSuccess else { throw CredentialStoreError.keychain(status) }
    }

    public func delete() throws {
        let status = SecItemDelete(query as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw CredentialStoreError.keychain(status)
        }
    }
}

/// For tests and previews.
public final class MemoryCredentialStore: CredentialStore, @unchecked Sendable {
    private let lock = NSLock()
    private var value: BrainCredentials?

    public init(_ value: BrainCredentials? = nil) {
        self.value = value
    }

    public func load() throws -> BrainCredentials? {
        lock.withLock { value }
    }

    public func save(_ credentials: BrainCredentials) throws {
        lock.withLock { value = credentials }
    }

    public func delete() throws {
        lock.withLock { value = nil }
    }
}
