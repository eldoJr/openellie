import SwiftUI

extension Color {
    /// Ellie's coral, a little lighter in dark mode. Defined in code to keep the
    /// asset catalog to the app icon and the brand mark.
    static let brand = Color(
        uiColor: UIColor { traits in
            traits.userInterfaceStyle == .dark
                ? UIColor(red: 1.0, green: 0.48, blue: 0.36, alpha: 1)
                : UIColor(red: 0.91, green: 0.33, blue: 0.23, alpha: 1)
        })
}

/// Ellie's mark, the full-bleed square from `assets/logo`, clipped to the same
/// continuous corner radius iOS uses for app icons. Decorative.
struct BrandMark: View {
    var size: CGFloat = 24
    var body: some View {
        Image("BrandMark")
            .resizable()
            .interpolation(.high)
            .frame(width: size, height: size)
            .clipShape(RoundedRectangle(cornerRadius: size * 0.2237, style: .continuous))
            .accessibilityHidden(true)
    }
}
