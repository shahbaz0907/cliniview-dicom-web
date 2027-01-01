import Foundation

struct StudySummary: Identifiable, Decodable {
    var id: String { study_instance_uid }
    let study_instance_uid: String
    let patient_name: String?
    let patient_id: String?
    let study_date: String?
    let study_description: String?
    let modality: String?
    let image_count: Int?
    let cine_count: Int?
}

struct DicomInstance: Identifiable, Decodable {
    var id: String { sop_instance_uid }
    let sop_instance_uid: String
    let instance_number: Int?
    let rows: Int?
    let columns: Int?
    let number_of_frames: Int?
}

private struct LoginResponse: Decodable {
    let ok: Bool
    let token: String?
}

private struct StudiesResponse: Decodable {
    let studies: [StudySummary]
}

private struct StudyDetailResponse: Decodable {
    let instances: [DicomInstance]
}

@MainActor
final class ApiClient: ObservableObject {
    @Published var baseUrl: String = UserDefaults.standard.string(forKey: "ge_server_url") ?? "http://192.168.1.121:8080"
    @Published var token: String = ""
    @Published var isLoggedIn: Bool = false

    private var cleanBase: String {
        baseUrl.trimmingCharacters(in: .whitespacesAndNewlines).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
    }

    func login(username: String, password: String) async throws {
        guard let url = URL(string: "\(cleanBase)/api/auth/login") else {
            throw URLError(.badURL)
        }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: [
            "username": username.trimmingCharacters(in: .whitespacesAndNewlines),
            "password": password
        ])

        let (data, resp) = try await URLSession.shared.data(for: req)
        guard let http = resp as? HTTPURLResponse, http.statusCode == 200 else {
            throw NSError(domain: "Auth", code: 401, userInfo: [NSLocalizedDescriptionKey: "Invalid credentials or unreachable server"])
        }
        let decoded = try JSONDecoder().decode(LoginResponse.self, from: data)
        guard let tok = decoded.token, !tok.isEmpty else {
            throw NSError(domain: "Auth", code: 500, userInfo: [NSLocalizedDescriptionKey: "Missing token"])
        }
        UserDefaults.standard.set(cleanBase, forKey: "ge_server_url")
        self.token = tok
        self.isLoggedIn = true
    }

    func logout() async {
        if let url = URL(string: "\(cleanBase)/api/auth/logout") {
            var req = URLRequest(url: url)
            req.httpMethod = "POST"
            req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            _ = try? await URLSession.shared.data(for: req)
        }
        self.token = ""
        self.isLoggedIn = false
    }

    func listStudies(search: String = "") async throws -> [StudySummary] {
        let q = search.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? ""
        guard let url = URL(string: "\(cleanBase)/api/studies?search=\(q)") else { return [] }
        var req = URLRequest(url: url)
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        let (data, resp) = try await URLSession.shared.data(for: req)
        guard let http = resp as? HTTPURLResponse, http.statusCode == 200 else {
            throw URLError(.badServerResponse)
        }
        return try JSONDecoder().decode(StudiesResponse.self, from: data).studies
    }

    func getInstances(studyUid: String) async throws -> [DicomInstance] {
        let enc = studyUid.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? studyUid
        guard let url = URL(string: "\(cleanBase)/api/studies/\(enc)") else { return [] }
        var req = URLRequest(url: url)
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        let (data, _) = try await URLSession.shared.data(for: req)
        return try JSONDecoder().decode(StudyDetailResponse.self, from: data).instances
    }

    func frameUrl(sopUid: String, frameIndex: Int) -> URL? {
        let enc = sopUid.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? sopUid
        let tok = token.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? ""
        return URL(string: "\(cleanBase)/api/instances/\(enc)/frame/\(frameIndex)?token=\(tok)")
    }

    func mprSliceUrl(studyUid: String, plane: String, index: Int) -> URL? {
        let enc = studyUid.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? studyUid
        let tok = token.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? ""
        return URL(string: "\(cleanBase)/api/studies/\(enc)/mpr/slice?plane=\(plane)&index=\(index)&token=\(tok)")
    }

    func getSyncState() async -> (studyUid: String, sopUid: String)? {
        guard let url = URL(string: "\(cleanBase)/api/sync/state") else { return nil }
        var req = URLRequest(url: url)
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        guard let (data, resp) = try? await URLSession.shared.data(for: req),
              let http = resp as? HTTPURLResponse, http.statusCode == 200,
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let sync = obj["sync"] as? [String: Any] else { return nil }
        return (sync["study_uid"] as? String ?? "", sync["sop_uid"] as? String ?? "")
    }

    func updateSyncState(studyUid: String, sopUid: String, frameIndex: Int = 0) async {
        guard let url = URL(string: "\(cleanBase)/api/sync/state") else { return }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: [
            "study_uid": studyUid,
            "sop_uid": sopUid,
            "frame_index": frameIndex
        ])
        _ = try? await URLSession.shared.data(for: req)
    }

    func saveClinicalNotes(studyUid: String, notes: String) async -> Bool {
        let enc = studyUid.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? studyUid
        guard let url = URL(string: "\(cleanBase)/api/studies/\(enc)") else { return false }
        var req = URLRequest(url: url)
        req.httpMethod = "PUT"
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: ["clinical_notes": notes])
        guard let (_, resp) = try? await URLSession.shared.data(for: req),
              let http = resp as? HTTPURLResponse else { return false }
        return http.statusCode == 200
    }
}
