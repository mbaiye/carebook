import "./globals.css";

export const metadata = {
  title: "Carebook",
  description: "Book, move or cancel a clinic appointment online.",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
