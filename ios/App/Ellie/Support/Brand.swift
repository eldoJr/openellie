import SwiftUI

extension Color {
    /// Ellie's coral, a little lighter in dark mode. Defined in code to keep the
    /// asset catalog to the app icon.
    static let brand = Color(
        uiColor: UIColor { traits in
            traits.userInterfaceStyle == .dark
                ? UIColor(red: 1.0, green: 0.48, blue: 0.36, alpha: 1)
                : UIColor(red: 0.91, green: 0.33, blue: 0.23, alpha: 1)
        })
}

/// The coral tile with the "e", as in the web UI. Decorative.
struct BrandMark: View {
    var size: CGFloat = 24

    var body: some View {
        RoundedRectangle(cornerRadius: size * 0.27, style: .continuous)
            .fill(Color.brand.gradient)
            .frame(width: size, height: size)
            .overlay {
                Text("e")
                    .font(.system(size: size * 0.62, weight: .bold, design: .rounded))
                    .foregroundStyle(.white)
                    .offset(y: -size * 0.03)
            }
            .accessibilityHidden(true)
    }
}
