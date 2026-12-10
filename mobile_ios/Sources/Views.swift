import SwiftUI

struct LoginView: View {
    @ObservedObject var api: ApiClient
    @State private var username = ""
    @State private var password = ""
    @State private var errorText: String?
    @State private var loading = false

    var body: some View {
        VStack(spacing: 16) {
            Spacer()
            Text("GE LOGIQ Totus")
                .font(.largeTitle.bold())
            Text("iOS DICOM Viewer (Local Wi-Fi)")
                .font(.subheadline)
                .foregroundColor(.cyan)

            TextField("Local Server URL", text: $api.baseUrl)
                .textFieldStyle(.roundedBorder)
                .autocapitalization(.none)
                .keyboardType(.URL)

            TextField("Username", text: $username)
                .textFieldStyle(.roundedBorder)
                .autocapitalization(.none)

            SecureField("Password", text: $password)
                .textFieldStyle(.roundedBorder)

            if let err = errorText {
                Text(err)
                    .foregroundColor(.red)
                    .font(.footnote)
            }

            Button {
                loading = true
                errorText = nil
                Task {
                    do {
                        try await api.login(username: username, password: password)
                    } catch {
                        errorText = error.localizedDescription
                    }
                    loading = false
                }
            } label: {
                Text(loading ? "Signing In..." : "Sign In")
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 10)
            }
            .buttonStyle(.borderedProminent)
            .disabled(loading)

            Spacer()
        }
        .padding(24)
    }
}

struct WorklistView: View {
    @ObservedObject var api: ApiClient
    @State private var studies: [StudySummary] = []
    @State private var search = ""

    var body: some View {
        NavigationStack {
            List(studies) { study in
                NavigationLink(destination: ViewerView(api: api, study: study)) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(study.patient_name ?? "Unknown")
                            .font(.headline)
                        Text("ID: \(study.patient_id ?? "-") • \(study.study_date ?? "-") • \(study.modality ?? "US") (\(study.image_count ?? 0) img)")
                            .font(.caption)
                            .foregroundColor(.secondary)
                    }
                }
            }
            .navigationTitle("Ultrasound Worklist")
            .searchable(text: $search, prompt: "Search Patient Name or ID")
            .onChange(of: search) { _, _ in Task { await refresh() } }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button("Refresh") { Task { await refresh() } }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Logout", role: .destructive) { Task { await api.logout() } }
                }
            }
            .task { await refresh() }
        }
    }

    private func refresh() async {
        studies = (try? await api.listStudies(search: search)) ?? []
    }
}

struct ViewerView: View {
    @ObservedObject var api: ApiClient
    let study: StudySummary

    @State private var instances: [DicomInstance] = []
    @State private var selected: DicomInstance?
    @State private var frameIndex = 0
    @State private var zoom: CGFloat = 1.0
    @State private var offset: CGSize = .zero
    @State private var playing = false

    var body: some View {
        VStack(spacing: 0) {
            GeometryReader { _ in
                ZStack {
                    Color.black
                    if let inst = selected, let url = api.frameUrl(sopUid: inst.sop_instance_uid, frameIndex: frameIndex) {
                        AsyncImage(url: url) { image in
                            image
                                .resizable()
                                .scaledToFit()
                                .scaleEffect(zoom)
                                .offset(offset)
                                .gesture(
                                    MagnificationGesture()
                                        .onChanged { val in zoom = min(max(val, 1.0), 6.0) }
                                )
                                .simultaneousGesture(
                                    DragGesture()
                                        .onChanged { val in offset = val.translation }
                                )
                        } placeholder: {
                            ProgressView()
                        }
                    }
                }
            }

            if let inst = selected, (inst.number_of_frames ?? 1) > 1 {
                HStack {
                    Button(playing ? "Pause" : "Play Cine") { playing.toggle() }
                        .buttonStyle(.bordered)
                    Spacer()
                    Text("\(frameIndex + 1) / \(inst.number_of_frames ?? 1)")
                        .font(.caption)
                }
                .padding(8)
                .background(Color(.secondarySystemBackground))
            }

            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(instances) { inst in
                        if let url = api.frameUrl(sopUid: inst.sop_instance_uid, frameIndex: 0) {
                            AsyncImage(url: url) { img in
                                img.resizable().scaledToFill()
                            } placeholder: {
                                Color.gray.opacity(0.3)
                            }
                            .frame(width: 76, height: 76)
                            .clipped()
                            .cornerRadius(6)
                            .overlay(
                                RoundedRectangle(cornerRadius: 6)
                                    .stroke(selected?.sop_instance_uid == inst.sop_instance_uid ? Color.cyan : Color.gray, lineWidth: 2)
                            )
                            .onTapGesture {
                                playing = false
                                frameIndex = 0
                                zoom = 1.0
                                offset = .zero
                                selected = inst
                            }
                        }
                    }
                }
                .padding(8)
            }
            .background(Color(.secondarySystemBackground))
        }
        .navigationTitle(study.patient_name ?? "Viewer")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("\(Int(zoom * 100))% ↺") {
                    zoom = 1.0
                    offset = .zero
                }
            }
        }
        .task {
            instances = (try? await api.getInstances(studyUid: study.study_instance_uid)) ?? []
            selected = instances.first
        }
        .task(id: playing) {
            guard playing, let inst = selected, (inst.number_of_frames ?? 1) > 1 else { return }
            let total = inst.number_of_frames ?? 1
            while playing {
                try? await Task.sleep(nanoseconds: 120_000_000)
                frameIndex = (frameIndex + 1) % total
            }
        }
    }
}
