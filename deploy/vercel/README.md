# vercel.app front door

This folder gives the hosted terminal a `something.vercel.app` address. Vercel does not run the terminal, it forwards every request to your server.

1. In `vercel.json`, replace `YOUR-SERVER-ADDRESS` with your server's public https address (no `https://`, it is already there).
2. Deploy this folder to Vercel (`vercel deploy --prod` from inside it, or import it in the Vercel dashboard with this folder as the root).
3. Set `PUBLIC_URL` in the server's `settings.txt` to the vercel.app address and restart the service.
