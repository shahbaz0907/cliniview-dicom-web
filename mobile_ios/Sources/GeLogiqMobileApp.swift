import SwiftUI

@main
struct GeLogiqMobileApp: App {
    @StateObject private var api = ApiClient()

    var body: some Scene {
        WindowGroup {
            Group {
                if api.isLoggedIn {
                    WorklistView(api: api)
                } else {
                    LoginView(api: api)
                }
            }
            .preferredColorScheme(.dark)
        }
    }
}
