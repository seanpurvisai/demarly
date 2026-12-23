# A tour of the Demarly workspace

Start with the [Docker quick start](../../README.md#quick-start), then open
[the sample map](http://localhost:8080/dev/map). If you use a different host, append
`/dev/map` to its address. Look for the **Demo** badge. The screenshots here use the built-in
sample workspace. You can explore it without connecting an account or starting a VM.

## 1. Find the team

Drag the background to orbit the team. Zoom in to read an agent's name, then select it to
inspect its role. Try **Full screen** for a larger view. Press Escape to return.

Switch to **2D** to see departments side by side. In your own workspace, you can save an
arrangement here. Moving agents in 3D leaves those positions alone.

![Studio departments in the light 2D view](../images/map-flat.png)

## 2. Follow one request

Open [Group chat](http://localhost:8080/dev/desk?thread=studio) and choose **From sales call to reel**.
Use **Replay** to see how four agents build on each other's answers. Choose **Show all** to skip ahead.
The replies are recorded examples. Typing into this chat does not send messages to a provider.

![The Studio group chat with links to notes under the agent replies](../images/desk-dark.png)

## 3. Check the source

Follow the discovery call link in the first reply. The local graph shows notes linked to this page.
Open another note in a tab, then return to the call. Edits in the demo are temporary, so use only
sample text and files. Reloading the page resets your changes.

![Discovery call notes with a file tree, outline and local graph](../images/knowledge-page.png)

Choose **Graph view** to explore all the notes. With the graph focused, use the arrow keys to
rotate, **+** and **-** to zoom, and **0** to fit the graph. Use **Locate a node** to find a
page by title. Switch to **2D** for a flat view.

## 4. Review access before connecting an app

In [Connections](http://localhost:8080/dev/connectors), use **Library** to find an app,
**Access** to check which agents can use it, and **Approvals** to inspect proposed actions.
The sample controls do not authorize accounts or send real requests.

## 5. Verify a real connection

Leave the demo through **Your agents** and [connect one agent](../../README.md#connect-your-first-agent).
Check these steps separately for each client.

1. Complete the connection wizard. For OAuth, sign in as the workspace owner. Keep setup tokens
   and private setup messages out of screenshots and shared conversations.
2. In the Desk, address that agent directly and ask it to reply with a short phrase without
   using any apps. If the client checks for work on demand, ask it to check its Demarly inbox.
3. Confirm the reply comes from the intended agent in the same thread. This checks delivery and
   return routing. App permissions are separate. Check **Access** before requesting a read.
4. For an existing managed computer, open its screen and confirm a current frame appears.
   When idle, take control and hand it back. Confirm the control indicator clears before sending
   another task. Starting a paid VM can incur charges.

If a task stays queued, check whether the client is online, whether someone holds control,
and whether the agent needs a manual inbox check. For a server installation, see the
[Hermes VPS guide](HERMES-VPS.md).
