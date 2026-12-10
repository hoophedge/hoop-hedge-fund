import { useState, useEffect } from 'react';
import { Alert, Box, Typography, Card, CardContent, TextField, Button, Chip, Grid, CircularProgress, Paper, Avatar, IconButton, Divider, FormControlLabel, Checkbox, MenuItem } from '@mui/material';
import { Send as SendIcon, BarChart as BarChartIcon, Person as PersonIcon, Assessment as AssessmentIcon, Download as DownloadIcon } from '@mui/icons-material';
import { runRoundTable, getModels } from '../utils/api';

// The analysts that can join a discussion; ids are the keys the API accepts
const personas = [
  { id: 'warren_buffett', name: 'Warren Buffett', avatar: '👴', color: '#85bb65', style: 'Value investing legend and CEO of Berkshire Hathaway' },
  { id: 'charlie_munger', name: 'Charlie Munger', avatar: '👨‍🦳', color: '#4a7c59', style: 'Buffett\'s right-hand man and mental model enthusiast' },
  { id: 'ben_graham', name: 'Ben Graham', avatar: '🧓', color: '#3a5f3a', style: 'Father of value investing, focus on margin of safety' },
  { id: 'cathie_wood', name: 'Cathie Wood', avatar: '👩‍💼', color: '#c04c8a', style: 'Disruptive innovation investor, founder of ARK Invest' },
  { id: 'bill_ackman', name: 'Bill Ackman', avatar: '👨‍💼', color: '#4169e1', style: 'Activist investor with high conviction bets' },
  { id: 'nancy_pelosi', name: 'Nancy Pelosi', avatar: '👩‍⚖️', color: '#008080', style: 'Focuses on policy & information asymmetry advantages' },
  { id: 'wsb', name: 'WSB', avatar: '🚀', color: '#ff4500', style: 'Meme stock enthusiast, looks for moonshots and short squeezes' },
  { id: 'technical_analyst', name: 'Technical Analyst', avatar: '📊', color: '#ffa500', style: 'Chart pattern expert, focuses on price action' },
  { id: 'fundamentals_analyst', name: 'Fundamental Analyst', avatar: '📈', color: '#ffffff', style: 'Examines financial statements and business metrics' },
  { id: 'sentiment_analyst', name: 'Sentiment Analyst', avatar: '📰', color: '#9370db', style: 'Focuses on news sentiment and public perception' },
  { id: 'valuation_analyst', name: 'Valuation Analyst', avatar: '💰', color: '#4682b4', style: 'Specialized in determining intrinsic value with multiple methods' },
];

const moderator = { name: 'Moderator', avatar: '🎙️', color: '#888888' };

// The API returns the transcript as text: blank-line separated turns that start with "Speaker: ".
const parseTranscript = (transcript) => {
  const turns = [];
  transcript.split(/\n\s*\n/).forEach((block) => {
    const match = block.trim().match(/^\**([^:*\n]{1,40}):\**\s*([\s\S]*)$/);
    const speaker = match && [moderator, ...personas].find(p => p.name === match[1].trim());
    if (speaker) {
      turns.push({ speaker: speaker.name, avatar: speaker.avatar, color: speaker.color, message: match[2] });
    } else if (turns.length > 0) {
      turns[turns.length - 1].message += `\n\n${block.trim()}`;
    } else if (block.trim()) {
      turns.push({ speaker: moderator.name, avatar: moderator.avatar, color: moderator.color, message: block.trim() });
    }
  });
  return turns;
};

export default function RoundTable() {
  const [tickers, setTickers] = useState('');
  const [selectedPersonas, setSelectedPersonas] = useState(['warren_buffett', 'charlie_munger', 'cathie_wood']);
  const [models, setModels] = useState([]);
  const [modelName, setModelName] = useState('');
  const [error, setError] = useState(null);
  const [isRunning, setIsRunning] = useState(false);
  const [conversation, setConversation] = useState(null);
  const [result, setResult] = useState(null);
  const [showAllPersonas, setShowAllPersonas] = useState(false);

  const handleTogglePersona = (personaId) => {
    if (selectedPersonas.includes(personaId)) {
      setSelectedPersonas(selectedPersonas.filter(id => id !== personaId));
    } else {
      setSelectedPersonas([...selectedPersonas, personaId]);
    }
  };

  const handleSelectAllPersonas = () => {
    if (selectedPersonas.length === personas.length) {
      setSelectedPersonas([]);
    } else {
      setSelectedPersonas(personas.map(p => p.id));
    }
  };

  useEffect(() => {
    getModels()
      .then((data) => setModels(data.models.map(([label, value]) => ({ label, value }))))
      .catch(() => setError('Could not reach the API server. Start it with: poetry run python webui.py --api'));
  }, []);

  const handleRunRoundTable = async () => {
    setIsRunning(true);
    setError(null);

    try {
      const ticker = tickers.trim().toUpperCase();
      const data = await runRoundTable({ ticker, modelName, selectedPersonas });
      const discussion = data[ticker];
      if (!discussion) {
        throw new Error('The server returned no discussion. Check the API server log.');
      }
      setResult(discussion);
      setConversation(parseTranscript(discussion.conversation_transcript));
    } catch (err) {
      setError(err.response?.data?.error || err.message);
    } finally {
      setIsRunning(false);
    }
  };

  return (
    <Box>
      <Typography variant="h4" component="h1" gutterBottom>
        Investment Round Table
      </Typography>
      
      {!conversation ? (
        <Card>
          <CardContent>
            <Typography variant="h6" gutterBottom>
              Configure Round Table Discussion
            </Typography>
            
            <TextField
              label="Ticker Symbol"
              fullWidth
              margin="normal"
              placeholder="AAPL"
              value={tickers}
              onChange={(e) => setTickers(e.target.value)}
              helperText="Enter a single ticker for in-depth discussion"
            />
            
            <TextField
              select
              label="LLM Model"
              fullWidth
              margin="normal"
              value={modelName}
              onChange={(e) => setModelName(e.target.value)}
            >
              {models.map((model) => (
                <MenuItem key={model.value} value={model.value}>{model.label}</MenuItem>
              ))}
            </TextField>
            
            <Box sx={{ my: 3 }}>
              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2 }}>
                <Typography variant="subtitle1">Select AI Personas for Discussion</Typography>
                <Button 
                  size="small" 
                  onClick={handleSelectAllPersonas}
                >
                  {selectedPersonas.length === personas.length ? 'Deselect All' : 'Select All'}
                </Button>
              </Box>
              
              <Box sx={{ maxHeight: '300px', overflowY: 'auto', pr: 1 }}>
                <Grid container spacing={2}>
                  {personas.map((persona) => (
                    <Grid item xs={12} sm={6} md={4} key={persona.id}>
                      <Card 
                        variant="outlined"
                        sx={{ 
                          cursor: 'pointer',
                          bgcolor: selectedPersonas.includes(persona.id) ? 'action.selected' : 'background.paper',
                          borderColor: selectedPersonas.includes(persona.id) ? 'primary.main' : 'divider',
                          '&:hover': {
                            borderColor: 'primary.main',
                          },
                        }}
                        onClick={() => handleTogglePersona(persona.id)}
                      >
                        <CardContent sx={{ py: 2, '&:last-child': { pb: 2 } }}>
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
                            <Avatar 
                              sx={{ 
                                bgcolor: persona.color,
                                width: 36,
                                height: 36,
                                fontSize: '1.2rem',
                              }}
                            >
                              {persona.avatar}
                            </Avatar>
                            <Box>
                              <Typography variant="subtitle2">
                                {persona.name}
                              </Typography>
                              <Typography variant="caption" color="text.secondary">
                                {persona.style}
                              </Typography>
                            </Box>
                          </Box>
                        </CardContent>
                      </Card>
                    </Grid>
                  ))}
                </Grid>
              </Box>
            </Box>
            
            <Box sx={{ mt: 3, display: 'flex', justifyContent: 'flex-end' }}>
              <Button
                variant="contained"
                onClick={handleRunRoundTable}
                disabled={!tickers.trim() || !modelName || selectedPersonas.length < 2 || isRunning}
                startIcon={isRunning ? <CircularProgress size={20} color="inherit" /> : <PersonIcon />}
              >
                {isRunning ? 'Generating Discussion...' : 'Start Round Table'}
              </Button>
            </Box>
            
            {isRunning && (
              <Alert severity="info" sx={{ mt: 3 }}>
                The selected analysts study the ticker first and then debate, so this can take several minutes.
              </Alert>
            )}
            
            {error && (
              <Alert severity="error" sx={{ mt: 3 }}>
                {error}
              </Alert>
            )}
          </CardContent>
        </Card>
      ) : (
        <Box>
          <Card sx={{ mb: 3 }}>
            <CardContent>
              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2 }}>
                <Typography variant="h6">Round Table Results: {tickers.trim().toUpperCase()}</Typography>
                <Chip 
                  label={result.signal.toUpperCase()} 
                  color={
                    result.signal === 'bullish' ? 'success' : 
                    result.signal === 'bearish' ? 'error' : 'warning'
                  }
                  sx={{ fontWeight: 'bold' }}
                />
              </Box>
              
              <Box sx={{ mb: 2 }}>
                <Typography variant="subtitle2" color="text.secondary">Confidence Level</Typography>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                  <Box sx={{ flexGrow: 1, bgcolor: 'background.paper', height: 10, borderRadius: 5, overflow: 'hidden' }}>
                    <Box 
                      sx={{ 
                        height: '100%', 
                        width: `${result.confidence}%`,
                        bgcolor: 
                          result.signal === 'bullish' ? 'success.main' : 
                          result.signal === 'bearish' ? 'error.main' : 'warning.main',
                        borderRadius: 5
                      }} 
                    />
                  </Box>
                  <Typography variant="body2">{result.confidence}%</Typography>
                </Box>
              </Box>
              
              <Box sx={{ mb: 2 }}>
                <Typography variant="subtitle2" color="text.secondary">Reasoning</Typography>
                <Typography variant="body2">{result.reasoning}</Typography>
              </Box>
              
              <Grid container spacing={2}>
                <Grid item xs={12} md={6}>
                  <Box>
                    <Typography variant="subtitle2" color="text.secondary">Consensus View</Typography>
                    <Typography variant="body2">{result.consensus_view}</Typography>
                  </Box>
                </Grid>
                <Grid item xs={12} md={6}>
                  <Box>
                    <Typography variant="subtitle2" color="text.secondary">Dissenting Opinions</Typography>
                    <Typography variant="body2">{result.dissenting_opinions}</Typography>
                  </Box>
                </Grid>
              </Grid>
              
              <Box sx={{ display: 'flex', justifyContent: 'flex-end', mt: 2 }}>
                <Button 
                  startIcon={<DownloadIcon />}
                  size="small"
                >
                  Export Results
                </Button>
              </Box>
            </CardContent>
          </Card>
          
          <Card>
            <CardContent>
              <Typography variant="h6" gutterBottom>
                Discussion Transcript
              </Typography>
              
              <Box sx={{ mb: 3, maxHeight: '500px', overflowY: 'auto', pr: 1 }}>
                {conversation.map((message, index) => (
                  <Box key={index} sx={{ mb: 2 }}>
                    <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1.5 }}>
                      <Avatar 
                        sx={{ 
                          bgcolor: message.color,
                          width: 36,
                          height: 36,
                          fontSize: '1.2rem',
                        }}
                      >
                        {message.avatar}
                      </Avatar>
                      <Box sx={{ flexGrow: 1 }}>
                        <Typography variant="subtitle2" sx={{ color: message.color }}>
                          {message.speaker}
                        </Typography>
                        <Typography variant="body2" sx={{ whiteSpace: 'pre-line' }}>
                          {message.message}
                        </Typography>
                      </Box>
                    </Box>
                  </Box>
                ))}
              </Box>
              
              <Box sx={{ display: 'flex', justifyContent: 'flex-end', gap: 2 }}>
                <Button
                  variant="outlined"
                  onClick={() => {
                    setConversation(null);
                    setResult(null);
                  }}
                >
                  New Discussion
                </Button>
              </Box>
            </CardContent>
          </Card>
        </Box>
      )}
    </Box>
  );
} 